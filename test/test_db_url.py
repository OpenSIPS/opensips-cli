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


class EnsureUserHostTests(unittest.TestCase):
    """issue #147: the host the MySQL user may connect from"""

    def run_ensure_user(self, db_url, host=None):
        from opensipscli.config import OpenSIPSCLIConfig
        cfg = OpenSIPSCLIConfig()
        if host:
            cfg.set_option("database_user_host", host)
        db = osdb.__new__(osdb)
        db.db_name = 'opensips'
        conn = Mock()
        db._osdb__conn = conn
        with patch('opensipscli.db.cfg', cfg), \
                patch('opensipscli.db.logger') as logger:
            ret = db.ensure_user(db_url)
        self.sql = " | ".join(str(c.args[0]) for c in conn.execute.call_args_list)
        self.warnings = " ".join(str(c.args[0]) % c.args[1:] if len(c.args) > 1
                                 else str(c.args[0])
                                 for c in logger.warning.call_args_list)
        return ret

    def test_default_host_is_any(self):
        self.assertTrue(self.run_ensure_user('mysql://opensips:secret@db'))
        self.assertIn("CREATE USER IF NOT EXISTS 'opensips'@'%'", self.sql)
        self.assertIn("FOR 'opensips'@'%'", self.sql)
        self.assertIn("TO 'opensips'@'%'", self.sql)

    def test_configured_host(self):
        self.assertTrue(self.run_ensure_user('mysql://opensips:secret@db',
                                             host='localhost'))
        self.assertIn("CREATE USER IF NOT EXISTS 'opensips'@'localhost'", self.sql)
        self.assertIn("FOR 'opensips'@'localhost'", self.sql)
        self.assertIn("TO 'opensips'@'localhost'", self.sql)
        self.assertNotIn("@'%'", self.sql)

    def test_warns_any_host_with_default_password(self):
        self.run_ensure_user('mysql://opensips:opensipsrw@db')
        self.assertIn("database_user_host", self.warnings)

    def test_no_warning_otherwise(self):
        self.run_ensure_user('mysql://opensips:opensipsrw@db', host='localhost')
        self.assertEqual(self.warnings, "")
        self.run_ensure_user('mysql://opensips:secret@db')
        self.assertEqual(self.warnings, "")

    def test_host_with_quote_is_refused(self):
        self.assertFalse(self.run_ensure_user('mysql://opensips:secret@db',
                                              host="x' OR '1"))
        self.assertEqual(self.sql, "")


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

    def test_postgresql_without_database_uses_db_name(self):
        # issue #79: Postgres would otherwise connect to a DB named after the user
        self.assertEqual(
            self.engine_url('postgresql+psycopg2://opensipsuser:pw@db:5432'),
            'postgresql+psycopg2://opensipsuser:pw@db:5432/opensips')

    def test_postgresql_with_database_is_kept(self):
        url = 'postgresql+psycopg2://postgres:pw@db:5432/postgres'
        self.assertEqual(self.engine_url(url), url)

    def test_mysql_without_database_is_kept(self):
        url = 'mysql://opensips:pw@db'
        self.assertEqual(self.engine_url(url), url)

    def test_other_urls_are_untouched(self):
        for url in ('mysql://opensips:opensipsrw@localhost/opensips',
                    'mysql://opensips:op%40ss@localhost',
                    'mysql://opensips:pw@[::1]:3306/opensips',
                    'postgresql+psycopg2://opensips:pw@db:5432/opensips',
                    'sqlite:////var/lib/opensips/opensips.sqlite'):
            self.assertEqual(self.engine_url(url), url)


class QueryStringTests(unittest.TestCase):
    """issue #115: driver options (e.g. TLS) in the URL query string"""

    MYSQL_TLS = 'ssl_ca=/etc/ssl/ca.pem&ssl_cert=/etc/ssl/c.pem'
    PG_TLS = 'sslmode=verify-full&sslrootcert=/etc/ssl/ca.pem'

    def test_parse_keeps_query_apart(self):
        for url, host, port, db in (
                ('mysql://u:p@h/opensips?' + self.MYSQL_TLS, 'h', None, 'opensips'),
                ('mysql://u:p@h?' + self.MYSQL_TLS, 'h', None, None),
                ('postgresql://u:p@h:5432?' + self.PG_TLS, 'h', 5432, None),
                ('postgresql://u:p@h:5432/db?' + self.PG_TLS, 'h', 5432, 'db')):
            u = make_url(url)
            self.assertEqual((u.host, u.port, u.database), (host, port, db), url)
            self.assertEqual(str(u), url)
        self.assertEqual(make_url('mysql://u:p@h/opensips?ssl_ca=/x').query,
                         'ssl_ca=/x')
        self.assertIsNone(make_url('mysql://u:p@h/opensips').query)

    def test_question_mark_in_password(self):
        u = make_url('mysql://u:p?ss@h/opensips?ssl_ca=/x')
        self.assertEqual((u.password, u.host, u.database, u.query),
                         ('p?ss', 'h', 'opensips', 'ssl_ca=/x'))

    def test_sqlite_query(self):
        u = make_url('sqlite:////var/lib/o.sqlite?mode=ro')
        self.assertEqual((u.database, u.query), ('/var/lib/o.sqlite', 'mode=ro'))

    def test_set_url_db_keeps_query(self):
        q = '?' + self.MYSQL_TLS
        for url, db, expected in (
                ('mysql://u:p@h/opensips' + q, 'other', 'mysql://u:p@h/other' + q),
                ('mysql://u:p@h' + q, 'opensips', 'mysql://u:p@h/opensips' + q),
                ('mysql://u:p@h/opensips' + q, None, 'mysql://u:p@h' + q),
                ('mysql://u:p@h' + q, None, 'mysql://u:p@h' + q),
                ('mysql://u:p@h/opensips', 'x', 'mysql://u:p@h/x'),
                ('mysql://u:p@h', None, 'mysql://u:p@h')):
            self.assertEqual(osdb.set_url_db(url, db), expected, url)

    def test_set_url_password_and_host_keep_query(self):
        url = 'mysql://root@h?' + self.MYSQL_TLS
        self.assertEqual(osdb.set_url_password(url, 'pw'),
                         'mysql://root:pw@h?' + self.MYSQL_TLS)
        self.assertEqual(osdb.set_url_host(url, 'db2'),
                         'mysql://root@db2?' + self.MYSQL_TLS)
        self.assertEqual(osdb.get_url_host(url), 'h')

    def test_engine_gets_query(self):
        engine_url = EngineURLTests.engine_url
        self.assertEqual(
            engine_url(self, 'postgresql+psycopg2://u:pw@db:5432?' + self.PG_TLS),
            'postgresql+psycopg2://u:pw@db:5432/opensips?' + self.PG_TLS)
        url = 'mysql://u:p@ss@db/opensips?' + self.MYSQL_TLS
        self.assertEqual(engine_url(self, url),
                         'mysql://u:p%40ss@db/opensips?' + self.MYSQL_TLS)

    def test_sqlite_db_url_keeps_query(self):
        self.assertEqual(osdb.sqlite_db_url('sqlite://?mode=ro', 'opensips'),
                         'sqlite:///opensips?mode=ro')


class ConnectErrorTests(unittest.TestCase):
    """the driver's reason is shown when the connection fails"""

    def test_reason_in_error(self):
        import sqlalchemy
        from opensipscli.db import osdbError
        orig = Exception("connection to server at \"db\" failed:\n"
                         "  certificate verify failed")
        err = sqlalchemy.exc.OperationalError("connect", {}, orig)
        with patch('opensipscli.db.sqlalchemy.create_engine') as create_engine:
            create_engine.return_value.connect.side_effect = err
            with self.assertRaises(osdbError) as ctx:
                osdb('postgresql+psycopg2://u:secret@db/opensips', 'opensips')
        msg = str(ctx.exception)
        self.assertEqual(msg, 'unable to connect to the database: connection '
                         'to server at "db" failed: certificate verify failed')
        self.assertNotIn('secret', msg)


if __name__ == "__main__":
    unittest.main()
