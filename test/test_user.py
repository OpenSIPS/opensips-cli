import os
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from opensipscli.modules import user as user_mod


class UserDBFailureTests(unittest.TestCase):
    """a failed query must not be reported as a success"""

    def setUp(self):
        self.module = user_mod.user()
        self.db = Mock()
        patcher = patch.object(self.module, 'user_db_connect',
                               return_value=(self.db, '3.2+'))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(user_mod, 'logger')
        self.logger = patcher.start()
        self.addCleanup(patcher.stop)

    def logged_success(self):
        return any("Successfully" in str(c.args[0])
                   for c in self.logger.info.call_args_list)

    def test_add_insert_fails(self):
        self.db.entry_exists.return_value = False
        self.db.insert.return_value = False
        self.assertEqual(self.module.do_add(['alice@example.org', 'pw']), -1)
        self.assertFalse(self.logged_success())
        self.logger.error.assert_called()

    def test_password_update_fails(self):
        self.db.entry_exists.return_value = True
        self.db.update.return_value = False
        self.assertEqual(self.module.do_password(['alice@example.org', 'pw']), -1)
        self.assertFalse(self.logged_success())
        self.logger.error.assert_called()

    def test_delete_fails(self):
        self.db.entry_exists.return_value = True
        self.db.delete.return_value = False
        self.assertEqual(self.module.do_delete(['alice@example.org']), -1)
        self.assertFalse(self.logged_success())
        self.logger.error.assert_called()

    def test_add_succeeds(self):
        self.db.entry_exists.return_value = False
        self.db.insert.return_value = Mock()  # a result object on success
        self.assertIs(self.module.do_add(['alice@example.org', 'pw']), True)
        self.assertTrue(self.logged_success())

    def error_text(self):
        return " ".join(str(c.args[0]) for c in self.logger.error.call_args_list)

    def test_add_without_password(self):
        # the message used to name the 'user' class instead of the username
        self.db.entry_exists.return_value = False
        with patch.object(self.module, 'user_get_password', return_value=None):
            self.assertEqual(self.module.do_add(['alice@example.org']), -1)
        self.db.insert.assert_not_called()
        self.assertIn("alice@example.org", self.error_text())

    def test_password_without_password(self):
        self.db.entry_exists.return_value = True
        with patch.object(self.module, 'user_get_password', return_value=None):
            self.assertEqual(self.module.do_password(['alice@example.org']), -1)
        self.db.update.assert_not_called()
        self.assertIn("alice@example.org", self.error_text())


class BadEngineTests(unittest.TestCase):
    """an unusable database URL is reported, not a TypeError (issue #128)"""

    def test_user_db_connect(self):
        from opensipscli.config import OpenSIPSCLIConfig
        cfg = OpenSIPSCLIConfig()
        cfg.set_option("database_url", '"sqlite:////tmp/opensips.sqlite"')
        with patch.object(user_mod, "cfg", cfg), \
                patch("opensipscli.db.cfg", cfg), \
                patch("opensipscli.db.logger"):
            self.assertEqual(user_mod.user().user_db_connect(), (None, None))

    def test_tls_db_connect(self):
        from opensipscli.config import OpenSIPSCLIConfig
        from opensipscli.modules import tls as tls_mod
        cfg = OpenSIPSCLIConfig()
        cfg.set_option("database_url", '"sqlite:////tmp/opensips.sqlite"')
        with patch.object(tls_mod, "cfg", cfg), \
                patch("opensipscli.db.cfg", cfg), \
                patch("opensipscli.db.logger"):
            self.assertIsNone(tls_mod.tls().tls_db_connect())


if __name__ == "__main__":
    unittest.main()
