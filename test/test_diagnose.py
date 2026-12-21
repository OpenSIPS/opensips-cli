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


if __name__ == "__main__":
    unittest.main()
