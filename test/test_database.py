import os
import sys
import tempfile
import unittest

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from opensipscli.modules import database as database_mod


class SchemaFileTests(unittest.TestCase):
    """avpops was renamed to sqlops in OpenSIPS 3.5 (usr_preferences table)"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def touch(self, module):
        path = os.path.join(self.tmp.name, module + "-create.sql")
        open(path, "w").close()
        return path

    def find(self, module):
        return database_mod.database.schema_file(self.tmp.name, module)

    def test_avpops_on_35_and_later(self):
        sqlops = self.touch("sqlops")
        self.assertEqual(self.find("avpops"), sqlops)
        self.assertEqual(self.find("sqlops"), sqlops)

    def test_sqlops_on_34(self):
        avpops = self.touch("avpops")
        self.assertEqual(self.find("avpops"), avpops)
        self.assertEqual(self.find("sqlops"), avpops)

    def test_own_file_wins(self):
        avpops = self.touch("avpops")
        sqlops = self.touch("sqlops")
        self.assertEqual(self.find("avpops"), avpops)
        self.assertEqual(self.find("sqlops"), sqlops)

    def test_other_modules(self):
        dialog = self.touch("dialog")
        self.assertEqual(self.find("dialog"), dialog)
        self.assertIsNone(self.find("nosuchmodule"))

    def test_standard_modules_found_in_35_schema(self):
        # every default module has a schema file in a 3.5+ layout
        for module in database_mod.STANDARD_DB_MODULES:
            if module != "avpops":
                self.touch(module)
        self.touch("sqlops")
        for module in database_mod.STANDARD_DB_MODULES:
            self.assertIsNotNone(self.find(module), module)


class SQLiteURLTests(unittest.TestCase):
    """issue #98: the SQLite file is the one in the URL, not the DB name"""

    def test_url_with_a_file(self):
        for url in ('sqlite:////var/lib/opensips/opensips.sqlite',
                    'sqlite:///opensips.sqlite'):
            self.assertEqual(database_mod.osdb.sqlite_db_url(url, 'opensips'), url)

    def test_url_without_a_file(self):
        self.assertEqual(database_mod.osdb.sqlite_db_url('sqlite://', 'opensips'),
                         'sqlite:///opensips')


class SQLiteCreateTests(unittest.TestCase):
    """issue #98: `database create` must build the configured SQLite file"""

    def setUp(self):
        from unittest.mock import patch
        from opensipscli import db as db_mod
        from opensipscli.config import OpenSIPSCLIConfig

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.tmp.name
        schema = os.path.join(d, "schema", "sqlite")
        os.makedirs(schema)
        with open(os.path.join(schema, "standard-create.sql"), "w") as f:
            f.write("CREATE TABLE version (table_name CHAR(32) NOT NULL, "
                    "table_version INTEGER DEFAULT 0 NOT NULL);\n")
        with open(os.path.join(schema, "acc-create.sql"), "w") as f:
            f.write("CREATE TABLE acc (id INTEGER PRIMARY KEY);\n")

        self.db_file = os.path.join(d, "data", "opensips.sqlite")
        os.makedirs(os.path.dirname(self.db_file))
        self.cwd = os.path.join(d, "cwd")
        os.makedirs(self.cwd)

        cfg = OpenSIPSCLIConfig()
        cfg.set_option("database_url", "sqlite:///" + self.db_file)
        cfg.set_option("database_name", "opensips")
        cfg.set_option("database_schema_path", os.path.join(d, "schema"))
        cfg.set_option("database_modules", "acc")
        cfg.set_option("database_force_drop", "yes")
        for target in (patch.object(database_mod, "cfg", cfg),
                       patch.object(db_mod, "cfg", cfg),
                       patch.object(database_mod, "logger"),
                       patch.object(db_mod, "logger")):
            target.start()
            self.addCleanup(target.stop)

        old_cwd = os.getcwd()
        os.chdir(self.cwd)
        self.addCleanup(os.chdir, old_cwd)

    def tables(self):
        import sqlite3
        conn = sqlite3.connect(self.db_file)
        try:
            return sorted(r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"))
        finally:
            conn.close()

    def test_create_and_drop(self):
        module = database_mod.database()
        self.assertEqual(module.do_create([]), 0)
        self.assertEqual(self.tables(), ["acc", "version"])
        # nothing created under the DB name in the current directory
        self.assertEqual(os.listdir(self.cwd), [])

        # a second create sees the existing database
        self.assertEqual(module.do_create([]), -1)

        self.assertEqual(module.do_drop([]), 0)
        self.assertFalse(os.path.exists(self.db_file))
        self.assertEqual(os.listdir(self.cwd), [])


if __name__ == "__main__":
    unittest.main()
