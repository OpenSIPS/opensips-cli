import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from opensipscli import db as db_mod
from opensipscli.cli import OpenSIPSCLI
from opensipscli.config import OpenSIPSCLIConfig
from opensipscli.modules import database as database_mod
from opensipscli.modules import tls as tls_mod
from opensipscli.modules import trap as trap_mod
from opensipscli.modules import user as user_mod


def exclude(module_cls):
    # the CLI calls __exclude__ on the class itself
    return module_cls.__exclude__(module_cls)


def make_cfg(**options):
    cfg = OpenSIPSCLIConfig()
    for k, v in options.items():
        cfg.set_option(k, v)
    return cfg


class ExcludedModuleReportTests(unittest.TestCase):
    """running an unavailable module says which one, and why"""

    def setUp(self):
        self.cli = OpenSIPSCLI.__new__(OpenSIPSCLI)
        self.cli.modules = {}
        self.cli.excluded_errs = {'database': ['first reason', 'second reason']}

    def test_reasons_are_logged(self):
        with patch('opensipscli.cli.logger.error') as error:
            ret = self.cli.run_command('database', 'create', [], [])
        self.assertEqual(ret, -1)
        logged = [c.args[0] % c.args[1:] if len(c.args) > 1 else c.args[0]
                  for c in error.call_args_list]
        self.assertIn("database", logged[0])
        self.assertEqual(logged[1:], ['first reason', 'second reason'])

    def test_unknown_module(self):
        with patch('opensipscli.cli.logger.error') as error:
            ret = self.cli.run_command('nosuchmodule', 'x', [], [])
        self.assertEqual(ret, -1)
        self.assertIn("nosuchmodule", error.call_args.args[0])


class DatabaseExcludeTests(unittest.TestCase):
    """issues #76, #127: 'database'/'user' excluded without saying why"""

    def check(self, module_cls, mod, cfg):
        with patch.object(mod, 'cfg', cfg):
            return exclude(module_cls)

    def test_without_sqlalchemy(self):
        cfg = make_cfg(database_url='mysql://opensips:opensipsrw@localhost')
        with patch.object(db_mod, 'sqlalchemy_available', False), \
                patch.object(db_mod, 'sqlalchemy_import_error',
                             ImportError("No module named 'sqlalchemy'")):
            for module_cls, mod in ((database_mod.database, database_mod),
                                    (user_mod.user, user_mod)):
                excluded, reasons = self.check(module_cls, mod, cfg)
                self.assertTrue(excluded)
                self.assertTrue(reasons)
                self.assertIn("SQLAlchemy", " ".join(reasons))

    def test_unknown_dialect(self):
        cfg = make_cfg(database_url='nosuchdb://opensips:secretpw@localhost')
        for module_cls, mod in ((database_mod.database, database_mod),
                                (user_mod.user, user_mod)):
            excluded, reasons = self.check(module_cls, mod, cfg)
            self.assertTrue(excluded)
            text = " ".join(reasons)
            self.assertIn("nosuchdb", text)
            self.assertIn("database_url", text)
            # never leak the password from the URL
            self.assertNotIn("secretpw", text)

    def test_postgres_scheme_hint(self):
        # SQLAlchemy 1.4+ only knows 'postgresql'
        if db_mod.osdb.has_dialect('postgres'):
            self.skipTest("this SQLAlchemy still accepts postgres://")
        cfg = make_cfg(database_url='postgres://opensips:opensipsrw@localhost')
        excluded, reasons = self.check(database_mod.database, database_mod, cfg)
        self.assertTrue(excluded)
        self.assertIn("postgresql://", " ".join(reasons))

    def test_usable_dialect_is_not_excluded(self):
        cfg = make_cfg(database_url='mysql://opensips:opensipsrw@localhost')
        for module_cls, mod in ((database_mod.database, database_mod),
                                (user_mod.user, user_mod)):
            self.assertFalse(self.check(module_cls, mod, cfg)[0])

    def test_user_checks_database_user_url(self):
        # database_user_url takes precedence over database_url for 'user'
        cfg = make_cfg(database_url='mysql://opensips:opensipsrw@localhost',
                       database_user_url='nosuchdb://opensips@localhost')
        excluded, reasons = self.check(user_mod.user, user_mod, cfg)
        self.assertTrue(excluded)
        self.assertIn("database_user_url", " ".join(reasons))


class TLSExcludeTests(unittest.TestCase):
    """issue #78: 'tls' excluded without saying why"""

    def test_without_crypto_library(self):
        with patch.object(tls_mod, 'openssl_version', None):
            excluded, reasons = exclude(tls_mod.tls)
        self.assertTrue(excluded)
        self.assertIn("cryptography", " ".join(reasons))

    def test_with_crypto_library(self):
        with patch.object(tls_mod, 'openssl_version', 'cryptography'):
            self.assertFalse(exclude(tls_mod.tls)[0])


class TrapExcludeTests(unittest.TestCase):

    def test_without_gdb(self):
        with patch.object(trap_mod.comm, 'valid', return_value=(True, None)), \
                patch.object(trap_mod.shutil, 'which', return_value=None):
            excluded, reasons = exclude(trap_mod.trap)
        self.assertTrue(excluded)
        self.assertIn("gdb", " ".join(reasons))

    def test_without_gdb_nor_mi(self):
        # trap works without MI (it falls back to pidof), but never without gdb
        with patch.object(trap_mod.comm, 'valid',
                          return_value=(False, ['Is OpenSIPS running?'])), \
                patch.object(trap_mod.shutil, 'which', return_value=None):
            excluded, reasons = exclude(trap_mod.trap)
        self.assertTrue(excluded)
        self.assertIn("gdb", " ".join(reasons))

    def test_with_gdb_without_mi(self):
        with patch.object(trap_mod.comm, 'valid',
                          return_value=(False, ['Is OpenSIPS running?'])), \
                patch.object(trap_mod.shutil, 'which', return_value='/usr/bin/gdb'):
            self.assertFalse(exclude(trap_mod.trap)[0])

    def test_with_gdb(self):
        with patch.object(trap_mod.comm, 'valid', return_value=(True, None)), \
                patch.object(trap_mod.shutil, 'which', return_value='/usr/bin/gdb'):
            self.assertFalse(exclude(trap_mod.trap)[0])


if __name__ == "__main__":
    unittest.main()
