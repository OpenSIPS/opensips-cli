import os
import sys
import unittest

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from opensipscli.config import OpenSIPSCLIConfig


class TestCustomOptionsEdgeCases(unittest.TestCase):
    def test_option_without_value_does_not_raise(self):
        cfg = OpenSIPSCLIConfig()
        cfg.set_custom_options(["foo"])
        self.assertNotIn("foo", cfg.custom_options)

    def test_empty_value_clears_existing_override(self):
        cfg = OpenSIPSCLIConfig()
        cfg.set_option("foo", "bar")
        cfg.set_custom_options(["foo"])
        self.assertNotIn("foo", cfg.custom_options)

    def test_key_value_still_sets_override(self):
        cfg = OpenSIPSCLIConfig()
        cfg.set_custom_options(["foo=bar"])
        self.assertEqual(cfg.custom_options["foo"], "bar")


class TestConfigFileValues(unittest.TestCase):
    """values are taken as written in the config file"""

    def parse(self, text, instance=None):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".cfg", delete=False) as f:
            f.write(text)
        self.addCleanup(os.unlink, f.name)
        cfg = OpenSIPSCLIConfig()
        cfg.parse(f.name)
        if instance:
            cfg.current_instance = instance
        return cfg

    def test_percent_in_value(self):
        # used to raise InterpolationSyntaxError (e.g. %2F in a password)
        cfg = self.parse("[default]\n"
                         "database_url: mysql://opensips:p%2Fss@localhost\n")
        self.assertEqual(cfg.get("database_url"),
                         "mysql://opensips:p%2Fss@localhost")
        self.assertEqual(cfg.to_dict()["database_url"],
                         "mysql://opensips:p%2Fss@localhost")

    def test_quoted_values(self):
        # issue #128: the quotes became part of the URL
        cfg = self.parse("[default]\n"
                         'database_url: "sqlite:////var/lib/opensips/opensips.sqlite"\n'
                         "prompt_name: 'proxy'\n"
                         'domain: "unbalanced\n')
        self.assertEqual(cfg.get("database_url"),
                         "sqlite:////var/lib/opensips/opensips.sqlite")
        self.assertEqual(cfg.get("prompt_name"), "proxy")
        self.assertEqual(cfg.get("domain"), '"unbalanced')
        self.assertEqual(cfg.to_dict()["prompt_name"], "proxy")

    def test_instance_inherits_default_section(self):
        cfg = self.parse("[default]\n"
                         'database_url: "mysql://a:b@host1"\n'
                         "[other]\n"
                         "prompt_name: other\n", instance="other")
        self.assertEqual(cfg.get("database_url"), "mysql://a:b@host1")
        self.assertEqual(cfg.get("prompt_name"), "other")
        self.assertTrue(cfg.has_instance("other"))


if __name__ == "__main__":
    unittest.main()
