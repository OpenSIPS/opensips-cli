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


if __name__ == "__main__":
    unittest.main()
