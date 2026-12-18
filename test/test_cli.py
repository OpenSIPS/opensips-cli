import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from opensipscli.cli import OpenSIPSCLI


def make_cli(command):
    """an OpenSIPSCLI running a single command, without loading any module"""
    cli = OpenSIPSCLI.__new__(OpenSIPSCLI)
    cli.execute = True
    cli.command = command
    return cli


class ExitCodeTests(unittest.TestCase):
    """issue #133: the exit code of `opensips-cli -x` must reflect the result"""

    def exit_code(self, ret):
        cli = make_cli(['user', 'add', 'alice@example.org', 'secret'])
        with patch.object(cli, 'run_command', return_value=ret):
            return cli.cmdloop()

    def test_true_is_success(self):
        self.assertEqual(self.exit_code(True), 0)

    def test_none_is_success(self):
        self.assertEqual(self.exit_code(None), 0)

    def test_zero_is_success(self):
        self.assertEqual(self.exit_code(0), 0)

    def test_false_is_failure(self):
        # same as the other failures: -1, i.e. exit status 255
        self.assertEqual(self.exit_code(False), -1)

    def test_negative_is_failure(self):
        self.assertNotEqual(self.exit_code(-1), 0)
        self.assertNotEqual(self.exit_code(-2), 0)

    def test_sys_exit_codes(self):
        # main() passes cmdloop()'s result straight to sys.exit()
        for ret, ok in ((True, True), (None, True), (0, True),
                        (False, False), (-1, False)):
            with self.assertRaises(SystemExit) as cm:
                sys.exit(self.exit_code(ret))
            code = cm.exception.code
            # sys.exit(None) and sys.exit(0) both exit with status 0
            self.assertEqual(code in (None, 0), ok, "ret=%r exit=%r" % (ret, code))


class InteractiveLineTests(unittest.TestCase):
    """issue #107: a malformed line must not crash the interactive shell"""

    def setUp(self):
        self.cli = make_cli([])
        self.cli.execute = False
        patcher = patch.object(self.cli, 'run_command', return_value=None)
        self.run_command = patcher.start()
        self.addCleanup(patcher.stop)

    def test_unclosed_quote_does_not_crash(self):
        with patch('opensipscli.cli.logger.error') as error:
            ret = self.cli.default('mi ul_rm_contact "sip:ikr22kje@83p973613760.invalid')
        # a truthy return value would stop the interactive loop
        self.assertFalse(ret)
        self.run_command.assert_not_called()
        error.assert_called()

    def test_trailing_backslash_is_dropped(self):
        self.cli.default('mi version\\')
        self.run_command.assert_called_once_with('mi', 'version', [], [])

    def test_quoted_params_are_kept_together(self):
        self.cli.default('mi ul_rm_contact location "sip:alice@example.org"')
        self.run_command.assert_called_once_with(
            'mi', 'ul_rm_contact', [], ['location', 'sip:alice@example.org'])


if __name__ == "__main__":
    unittest.main()
