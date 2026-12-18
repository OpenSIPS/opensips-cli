import os
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from opensipscli import db as db_mod
from opensipscli.db import osdb
from opensipscli.modules import database as database_mod


def installed(*modules):
    """pretend only these DB driver modules are installed"""
    return patch.object(db_mod, 'module_installed',
                        side_effect=lambda name: name in modules)


class DriverFallbackTests(unittest.TestCase):
    """issue #130: SQLAlchemy's default driver is not the one installed
    (e.g. SQLAlchemy 2.1 wants psycopg, Debian ships python3-psycopg2)"""

    URL = 'postgresql://opensips:opensipsrw@localhost/opensips'

    def test_default_driver_installed(self):
        with patch.object(osdb, 'default_driver_available', return_value=True):
            self.assertEqual(osdb.with_available_driver(self.URL), self.URL)

    def test_falls_back_to_psycopg2(self):
        with patch.object(osdb, 'default_driver_available', return_value=False), \
                installed('psycopg2'):
            self.assertEqual(osdb.with_available_driver(self.URL),
                'postgresql+psycopg2://opensips:opensipsrw@localhost/opensips')

    def test_falls_back_to_pg8000(self):
        with patch.object(osdb, 'default_driver_available', return_value=False), \
                installed('pg8000'):
            self.assertTrue(osdb.with_available_driver(self.URL).
                            startswith('postgresql+pg8000://'))

    def test_no_driver_installed(self):
        with patch.object(osdb, 'default_driver_available', return_value=False), \
                installed():
            self.assertEqual(osdb.with_available_driver(self.URL), self.URL)

    def test_explicit_driver_is_kept(self):
        url = 'postgresql+psycopg://opensips:opensipsrw@localhost/opensips'
        with patch.object(osdb, 'default_driver_available', return_value=False), \
                installed('psycopg2'):
            self.assertEqual(osdb.with_available_driver(url), url)

    def test_other_dialects_are_kept(self):
        for url in ('mysql://opensips:opensipsrw@localhost',
                    'sqlite:////var/lib/opensips/opensips.sqlite'):
            with patch.object(osdb, 'default_driver_available', return_value=False), \
                    installed('psycopg2'):
                self.assertEqual(osdb.with_available_driver(url), url)

    def test_engine_gets_the_fallback_url(self):
        with patch.object(osdb, 'default_driver_available', return_value=False), \
                installed('psycopg2'), \
                patch('opensipscli.db.sqlalchemy.create_engine') as create_engine:
            create_engine.return_value.connect.return_value = Mock()
            db = osdb(self.URL, 'opensips')
        self.assertTrue(create_engine.call_args.args[0].
                        startswith('postgresql+psycopg2://'))
        self.assertEqual(db.dialect, 'postgresql')


class MissingDriverTests(unittest.TestCase):
    """issue #130: a missing driver must be reported, not crash"""

    def setUp(self):
        patcher = patch.object(db_mod, 'logger')
        self.logger = patcher.start()
        self.addCleanup(patcher.stop)

    def connect(self, url):
        err = ModuleNotFoundError("No module named 'psycopg'")
        with patch.object(osdb, 'with_available_driver', side_effect=lambda u: u), \
                patch('opensipscli.db.sqlalchemy.create_engine', side_effect=err):
            return osdb(url, 'opensips')

    def logged(self):
        return " ".join(str(c.args[0]) % c.args[1:] if len(c.args) > 1
                        else str(c.args[0])
                        for c in self.logger.error.call_args_list)

    def test_raises_driver_error(self):
        with self.assertRaises(db_mod.osdbDriverError):
            self.connect('postgresql://opensips:secretpw@localhost/opensips')
        text = self.logged()
        self.assertIn("psycopg", text)
        self.assertIn("postgresql", text)
        self.assertNotIn("secretpw", text)

    def test_get_db_returns_none(self):
        module = database_mod.database.__new__(database_mod.database)
        err = ModuleNotFoundError("No module named 'psycopg'")
        with patch.object(osdb, 'with_available_driver', side_effect=lambda u: u), \
                patch('opensipscli.db.sqlalchemy.create_engine', side_effect=err):
            self.assertIsNone(module.get_db(
                'postgresql://opensips:opensipsrw@localhost', 'opensips'))

    def test_get_db_other_errors_return_none(self):
        module = database_mod.database.__new__(database_mod.database)
        with patch.object(database_mod, 'osdb',
                          side_effect=db_mod.osdbError("unable to connect")), \
                patch.object(database_mod, 'logger'):
            self.assertIsNone(module.get_db(
                'mysql://opensips:opensipsrw@localhost', 'opensips'))


if __name__ == "__main__":
    unittest.main()
