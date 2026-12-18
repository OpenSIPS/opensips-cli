import os
import sys
import unittest
from unittest.mock import Mock, patch
from urllib.parse import unquote

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from opensipscli.db import DBURL, make_url, osdb


class PasswordEscapeTests(unittest.TestCase):
    """issue #106: special characters in the database password"""

    def password_sent(self, url):
        # what the database driver receives, once the URL is decoded
        return unquote(make_url(url).password)

    def test_escape_each_symbol_with_its_own_code(self):
        self.assertEqual(DBURL.escape_pass('a@b'), 'a%40b')
        self.assertEqual(DBURL.escape_pass('a/b'), 'a%2Fb')
        self.assertEqual(DBURL.escape_pass('a@b/c'), 'a%40b%2Fc')

    def test_at_sign_in_config_url(self):
        url = 'mysql://opensips:p@ss@localhost/opensips'
        self.assertEqual(self.password_sent(url), 'p@ss')
        self.assertEqual(make_url(url).host, 'localhost')
        self.assertEqual(make_url(url).database, 'opensips')

    def test_encoded_slash_in_config_url(self):
        # a '/' in the URL itself must be written as %2F
        url = 'mysql://opensips:p%2Fss@localhost/opensips'
        self.assertEqual(self.password_sent(url), 'p/ss')

    def test_prompted_password_with_special_chars(self):
        # the password typed at the prompt, added with set_url_password()
        # typed passwords are literal: a '%' is not an escape sequence there
        for pwd in ('p@ss', 'p/ss', 'p@s/s:w', 'p:ss', 'p%40ss', '100%', 'p ss'):
            url = osdb.set_url_password('mysql://root@localhost', pwd)
            self.assertEqual(self.password_sent(url), pwd, url)
            self.assertEqual(make_url(url).host, 'localhost')

    def test_plain_password_unchanged(self):
        url = osdb.set_url_password('mysql://root@localhost', 'secret')
        self.assertEqual(url, 'mysql://root:secret@localhost')


class EnsureUserPasswordTests(unittest.TestCase):
    """database create must give the DB user the real password, not the
    URL-encoded one ('op@ss', not 'op%40ss')"""

    def sql_run(self, db_url):
        db = osdb.__new__(osdb)
        db.db_name = 'opensips'
        conn = Mock()
        db._osdb__conn = conn
        db.ensure_user(db_url)
        return [str(c.args[0]) for c in conn.execute.call_args_list]

    def test_mysql_password_is_decoded(self):
        for url, pwd in (('mysql://opensips:op@ss@localhost', 'op@ss'),
                         ('mysql://opensips:op%2Fss@localhost', 'op/ss')):
            sql = " ".join(self.sql_run(url))
            self.assertIn("IDENTIFIED BY '{}'".format(pwd), sql)
            self.assertNotIn("%40", sql)
            self.assertNotIn("%2F", sql)

    def test_postgresql_password_is_decoded(self):
        db = osdb.__new__(osdb)
        db.db_name = 'opensips'
        db._osdb__conn = Mock()
        with patch.object(db, 'exists_role', return_value=False), \
                patch.object(db, 'create_role', return_value=True) as create_role, \
                patch.object(db, 'grant_db_options'), \
                patch.object(db, 'grant_public_schema', create=True):
            db.ensure_user('postgresql://opensips:op@ss@localhost')
        for call in create_role.call_args_list:
            self.assertEqual(call.args[1], 'op@ss')


class EngineURLTests(unittest.TestCase):
    """the URL handed to SQLAlchemy, which ends the password at the first '@'"""

    def engine_url(self, db_url):
        with patch('opensipscli.db.sqlalchemy.create_engine') as create_engine:
            create_engine.return_value.connect.return_value = Mock()
            osdb(db_url, 'opensips')
        return create_engine.call_args.args[0]

    def test_at_sign_in_password_is_encoded(self):
        self.assertEqual(self.engine_url('mysql://opensips:op@ss@localhost/opensips'),
                         'mysql://opensips:op%40ss@localhost/opensips')

    def test_other_urls_are_untouched(self):
        for url in ('mysql://opensips:opensipsrw@localhost/opensips',
                    'mysql://opensips:op%40ss@localhost',
                    'mysql://opensips:pw@[::1]:3306/opensips',
                    'postgresql+psycopg2://opensips:pw@db:5432/opensips',
                    'sqlite:////var/lib/opensips/opensips.sqlite'):
            self.assertEqual(self.engine_url(url), url)


if __name__ == "__main__":
    unittest.main()
