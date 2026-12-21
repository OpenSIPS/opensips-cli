import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from opensipscli.modules import diagnose as diagnose_mod


class FakeOpenSIPS:
    """answers the MI commands of `diagnose load` for a set of TCP workers"""

    def __init__(self, workers):
        self.workers = workers
        self.ts = 1000

    def execute(self, cmd, params=None, silent=False):
        procs = [0] + list(self.workers)  # 0: the attendant
        if cmd == 'ps':
            return {'Processes': [
                {'ID': i, 'PID': 100 + i,
                 'Type': 'attendant' if i == 0 else 'TCP receiver'}
                for i in procs]}
        if cmd == 'get_statistics':
            self.ts += 1
            stats = {'core:timestamp': str(self.ts)}
            # like OpenSIPS, only the workers have load statistics
            for i in self.workers:
                stats['load:load-proc-{}'.format(i)] = '1'
                stats['load:load1m-proc-{}'.format(i)] = '2'
                stats['load:load10m-proc-{}'.format(i)] = '3'
            return stats
        raise AssertionError("unexpected MI command " + cmd)


class DiagnoseLoadScalingTests(unittest.TestCase):
    """issue #116: process auto-scaling while `diagnose load` runs"""

    def setUp(self):
        self.opensips = FakeOpenSIPS(range(1, 5))
        for target in (patch.object(diagnose_mod.comm, 'execute',
                                    side_effect=self.opensips.execute),
                       patch.object(diagnose_mod.os, 'system'),
                       patch.object(diagnose_mod, 'have_psutil', False)):
            target.start()
            self.addCleanup(target.stop)
        self.module = diagnose_mod.diagnose.__new__(diagnose_mod.diagnose)
        self.ppgroups = [self.module.get_opensips_pgroups()]

    def screen(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertTrue(self.module.diagnose_load_loop(self.ppgroups, ['tcp']))
        return out.getvalue()

    def shown(self, screen):
        return [line.split()[1] for line in screen.splitlines()
                if line.strip().startswith('Process ')]

    def test_scale_down(self):
        self.assertEqual(self.shown(self.screen()), ['1', '2', '3', '4'])
        self.opensips.workers = range(1, 3)
        screen = self.screen()
        self.assertEqual(self.shown(screen), ['1', '2'])
        self.assertNotIn('??', screen)

    def test_scale_up(self):
        self.screen()
        self.opensips.workers = range(1, 7)
        self.assertEqual(self.shown(self.screen()), ['1', '2', '3', '4', '5', '6'])

    def test_no_ps_while_stable(self):
        self.screen()
        self.screen()
        calls = [c.args[0] for c in diagnose_mod.comm.execute.call_args_list]
        # one 'ps' when starting, none while the processes stay the same
        self.assertEqual(calls.count('ps'), 1)


# /proc/net/udp{,6} as a little-endian Linux prints them (rx_queue in field 5)
PROC_NET_UDP = """\
   sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode ref pointer drops
  1: 0100007F:13C4 00000000:0000 07 00000000:00000100 00:00000000 00000000     0        0 1 2 0 0
  2: 0100007F:0400 00000000:0000 07 00000000:00000200 00:00000000 00000000     0        0 3 2 0 0
"""
PROC_NET_UDP6 = """\
  sl  local_address                         remote_address                        st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode ref pointer drops
  1: 00000000000000000000000001000000:13C4 00000000000000000000000000000000:0000 07 00000000:00000300 00:00000000 00000000     0        0 4 2 0 0
  2: B80D0120000000000000000001000000:13C5 00000000000000000000000000000000:0000 07 00000000:00000000 00:00000000 00000000     0        0 5 2 0 0
  3: 00000000000000000000000000000000:13C6 00000000000000000000000000000000:0000 07 00000000:00000400 00:00000000 00000000     0        0 6 2 0 0
"""


class ProcNetAddressTests(unittest.TestCase):
    """issue #7: find an OpenSIPS UDP socket in /proc/net/udp{,6}"""

    def addr(self, iface, byteorder='little'):
        return diagnose_mod.proc_net_addr(iface, byteorder)

    def test_ipv4(self):
        self.assertEqual(self.addr('udp:127.0.0.1:5060'), '0100007F:13C4')
        self.assertEqual(self.addr('udp:0.0.0.0:5060'), '00000000:13C4')
        self.assertEqual(self.addr('udp:127.0.0.1:5060', 'big'), '7F000001:13C4')

    def test_port_is_zero_padded(self):
        self.assertEqual(self.addr('udp:127.0.0.1:1024'), '0100007F:0400')
        self.assertEqual(self.addr('udp:10.0.0.1:80'), '0100000A:0050')

    def test_ipv6(self):
        self.assertEqual(self.addr('udp:[::1]:5060'),
                         '00000000000000000000000001000000:13C4')
        self.assertEqual(self.addr('udp:[2001:db8::1]:5061'),
                         'B80D0120000000000000000001000000:13C5')
        self.assertEqual(self.addr('udp:[::]:5062'), '0' * 32 + ':13C6')
        self.assertEqual(self.addr('udp:[::1]:5060', 'big'),
                         '00000000000000000000000000000001:13C4')

    def test_unparsable(self):
        for iface in ('udp:myhost:5060', 'udp:[::1]', 'TCP', 'udp:1.2.3.4:x'):
            self.assertIsNone(self.addr(iface), iface)


class ReceiveQueueTests(unittest.TestCase):
    """issue #7: the receive queue of IPv4 and IPv6 UDP interfaces"""

    def setUp(self):
        import tempfile
        tmp = tempfile.mkdtemp()
        self.addCleanup(__import__('shutil').rmtree, tmp)
        files = []
        for name, content in (('udp', PROC_NET_UDP), ('udp6', PROC_NET_UDP6)):
            files.append(os.path.join(tmp, name))
            with open(files[-1], 'w') as f:
                f.write(content)
        # a missing file (e.g. IPv6 disabled) is skipped
        files.append(os.path.join(tmp, 'missing'))
        for target in (patch.object(diagnose_mod, 'UDP_QUEUE_FILES', files),
                       patch.object(diagnose_mod.sys, 'byteorder', 'little'),
                       patch.object(diagnose_mod.os, 'system'),
                       patch.object(diagnose_mod, 'have_psutil', False)):
            target.start()
            self.addCleanup(target.stop)

    def queues(self, ifaces):
        workers = {i + 1: 'SIP receiver ' + iface for i, iface in enumerate(ifaces)}

        def execute(cmd, params=None, silent=False):
            if cmd == 'ps':
                return {'Processes': [{'ID': i, 'PID': 100 + i, 'Type': t}
                                      for i, t in workers.items()]}
            stats = {'core:timestamp': '1000'}
            for i in workers:
                for k in ('load', 'load1m', 'load10m'):
                    stats['load:{}-proc-{}'.format(k, i)] = '0'
            return stats

        module = diagnose_mod.diagnose.__new__(diagnose_mod.diagnose)
        out = io.StringIO()
        with patch.object(diagnose_mod.comm, 'execute', side_effect=execute), \
                redirect_stdout(out):
            ppgroups = [module.get_opensips_pgroups()]
            self.assertTrue(module.diagnose_load_loop(ppgroups, ['udp']))
        return [line.split(':', 1)[1].strip() for line in out.getvalue().splitlines()
                if 'Receive Queue' in line]

    def test_queues(self):
        self.assertEqual(self.queues(['udp:127.0.0.1:5060', 'udp:127.0.0.1:1024',
                                      'udp:[::1]:5060', 'udp:[2001:db8::1]:5061',
                                      'udp:[::]:5062', 'udp:[::1]:9999']),
                         ['256.0 bytes', '512.0 bytes', '768.0 bytes',
                          '0.0 bytes', '1.0KB', '???'])


if __name__ == "__main__":
    unittest.main()
