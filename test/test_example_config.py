import os
import re
import tempfile
import unittest

from opensipscli import defaults
from opensipscli.config import OpenSIPSCLIConfig
from opensipscli.modules.database import STANDARD_DB_MODULES

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
EXAMPLE = os.path.join(ROOT, "etc", "opensips-cli.example.cfg")


class ExampleConfigTests(unittest.TestCase):
    """the example config must keep up with the settings and their defaults"""

    def setUp(self):
        with open(EXAMPLE) as f:
            self.lines = f.read().splitlines()

    def load(self, lines):
        with tempfile.NamedTemporaryFile("w", suffix=".cfg", delete=False) as f:
            f.write("\n".join(lines) + "\n")
        self.addCleanup(os.unlink, f.name)
        cfg = OpenSIPSCLIConfig()
        cfg.parse(f.name)
        return cfg

    def uncommented(self):
        """
        the example with every [default] setting enabled; when a setting is
        shown several times, only the first one is the default
        """
        seen = set()
        lines = []
        for line in self.lines:
            if line.startswith("#["):
                break
            setting = re.match(r"#(\w+): ", line)
            if setting and setting.group(1) not in seen:
                seen.add(setting.group(1))
                line = line[1:]
            lines.append(line)
        return self.load(lines)

    def test_changes_nothing_as_shipped(self):
        cfg = self.load(self.lines)
        self.assertEqual(cfg.to_dict(), defaults.DEFAULT_VALUES)
        self.assertEqual(cfg.config.sections(), [])

    def test_shows_the_default_values(self):
        shown = self.uncommented().to_dict()
        listed = {m.group(1) for m in
                  (re.match(r"#(\w+): ", line) for line in self.lines) if m}
        self.assertEqual(set(defaults.DEFAULT_VALUES) - listed, set())

        for key, value in defaults.DEFAULT_VALUES.items():
            if key == "trap_file":
                # ends in the current time
                self.assertTrue(value.startswith(shown[key]))
                continue
            with self.subTest(key):
                self.assertEqual(os.path.expanduser(shown[key]), value)
        self.assertEqual(shown["database_modules"].split(),
                         STANDARD_DB_MODULES)

    def test_settings_are_documented(self):
        docs = [os.path.join(ROOT, "README.md")]
        modules = os.path.join(ROOT, "docs", "modules")
        docs += [os.path.join(modules, f) for f in os.listdir(modules)]
        text = ""
        for doc in docs:
            with open(doc, encoding="utf-8") as f:
                text += f.read()
        missing = [key for key in self.uncommented().to_dict()
                   if not re.search(r"\b%s\b" % key, text)]
        self.assertEqual(missing, [])

    def test_second_instance(self):
        start = next(i for i, line in enumerate(self.lines)
                     if line.startswith("#["))
        cfg = self.load(self.lines[:start] +
                        [line[1:] for line in self.lines[start:]])
        name, = cfg.config.sections()
        cfg.set_instance(name)
        self.assertEqual(cfg.get("communication_type"), "http")
        # not set by the instance
        self.assertEqual(cfg.get("database_name"), "opensips")


if __name__ == "__main__":
    unittest.main()
