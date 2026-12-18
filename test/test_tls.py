import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from opensipscli.config import OpenSIPSCLIConfig
from opensipscli.modules import tls as tls_mod

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
except ImportError:
    x509 = None

try:
    from OpenSSL import crypto
except ImportError:
    crypto = None


needs_cryptography = unittest.skipIf(
        x509 is None or tls_mod.openssl_version != 'cryptography',
        "cryptography library not available")


class TLSCertTestCase(unittest.TestCase):
    """runs rootCA/userCERT in a temporary directory, without prompting"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.tmp.name
        self.ca_dir = os.path.join(d, "rootCA")
        self.user_dir = os.path.join(d, "user")
        self.ca_cert = os.path.join(self.ca_dir, "cacert.pem")
        self.ca_key = os.path.join(self.ca_dir, "private", "cakey.pem")
        self.user_cert = os.path.join(self.user_dir, "user-cert.pem")
        self.user_key = os.path.join(self.user_dir, "user-privkey.pem")
        self.user_calist = os.path.join(self.user_dir, "user-calist.pem")

        self.cfg = OpenSIPSCLIConfig()
        for prefix, cn in (("ca", "Test Root CA"), ("user", "sip.example.org")):
            self.cfg.set_option("tls_%s_common_name" % prefix, cn)
            self.cfg.set_option("tls_%s_country" % prefix, "RO")
            self.cfg.set_option("tls_%s_state" % prefix, "Bucharest")
            self.cfg.set_option("tls_%s_locality" % prefix, "Bucharest")
            self.cfg.set_option("tls_%s_organisation" % prefix, "OpenSIPS")
            self.cfg.set_option("tls_%s_organisational_unit" % prefix, "Test")
            self.cfg.set_option("tls_%s_notafter" % prefix, "86400")
            self.cfg.set_option("tls_%s_md" % prefix, "SHA256")
            # small keys keep the test fast
            self.cfg.set_option("tls_%s_key_size" % prefix, "1024")
            self.cfg.set_option("tls_%s_overwrite" % prefix, "yes")
        self.cfg.set_option("tls_ca_dir", self.ca_dir)
        self.cfg.set_option("tls_ca_cert_file", "cacert.pem")
        self.cfg.set_option("tls_ca_key_file", "private/cakey.pem")
        self.cfg.set_option("tls_user_dir", self.user_dir)
        self.cfg.set_option("tls_user_cert_file", "user-cert.pem")
        self.cfg.set_option("tls_user_key_file", "user-privkey.pem")
        self.cfg.set_option("tls_user_calist_file", "user-calist.pem")
        self.cfg.set_option("tls_user_cacert", self.ca_cert)
        self.cfg.set_option("tls_user_cakey", self.ca_key)

    def run_cmd(self, cmd):
        with patch.object(tls_mod, "cfg", self.cfg):
            return getattr(tls_mod.tls(), "do_" + cmd)([])


@needs_cryptography
class TLSCryptographyCertTests(TLSCertTestCase):
    """rootCA/userCERT generation with the cryptography library"""

    def setUp(self):
        super().setUp()
        # success is None, so `opensips-cli -x` exits with 0
        self.assertIsNone(self.run_cmd("rootCA"))
        self.assertIsNone(self.run_cmd("userCERT"))

    @staticmethod
    def load_cert(path):
        with open(path, "rb") as f:
            return x509.load_pem_x509_certificate(f.read())

    @staticmethod
    def load_key(path):
        with open(path, "rb") as f:
            return serialization.load_pem_private_key(f.read(), password=None)

    @staticmethod
    def public_der(key):
        return key.public_bytes(serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo)

    def test_root_ca_is_a_ca(self):
        # issue #141: the root CA was generated with CA:FALSE
        bc = self.load_cert(self.ca_cert).extensions.get_extension_for_class(
                x509.BasicConstraints).value
        self.assertTrue(bc.ca)

    def test_user_cert_is_not_a_ca(self):
        bc = self.load_cert(self.user_cert).extensions.get_extension_for_class(
                x509.BasicConstraints).value
        self.assertFalse(bc.ca)

    def test_user_cert_carries_user_public_key(self):
        # issue #142: the user cert was issued for the CA's public key
        cert = self.load_cert(self.user_cert)
        user_key = self.load_key(self.user_key)
        ca_key = self.load_key(self.ca_key)
        self.assertEqual(self.public_der(cert.public_key()),
                         self.public_der(user_key.public_key()))
        self.assertNotEqual(self.public_der(cert.public_key()),
                            self.public_der(ca_key.public_key()))

    def test_user_cert_issued_by_root_ca(self):
        ca = self.load_cert(self.ca_cert)
        cert = self.load_cert(self.user_cert)
        self.assertEqual(cert.issuer, ca.subject)
        cert.verify_directly_issued_by(ca)

    def test_calist_is_the_root_ca(self):
        self.assertEqual(self.load_cert(self.user_calist),
                         self.load_cert(self.ca_cert))

    @unittest.skipIf(crypto is None, "pyOpenSSL not available")
    def test_openssl_verifies_chain(self):
        # what OpenSIPS (OpenSSL) does when it checks the certificate
        store = crypto.X509Store()
        with open(self.ca_cert, "rb") as f:
            store.add_cert(crypto.load_certificate(crypto.FILETYPE_PEM, f.read()))
        with open(self.user_cert, "rb") as f:
            leaf = crypto.load_certificate(crypto.FILETYPE_PEM, f.read())
        crypto.X509StoreContext(store, leaf).verify_certificate()


@needs_cryptography
class TLSCertErrorTests(TLSCertTestCase):
    """errors make rootCA/userCERT return -1, so `opensips-cli -x` fails"""

    def setUp(self):
        super().setUp()
        patcher = patch.object(tls_mod, "logger")
        self.logger = patcher.start()
        self.addCleanup(patcher.stop)

    def run_cmd(self, cmd):
        self.logger.reset_mock()
        ret = super().run_cmd(cmd)
        # every failure must also be reported to the user
        if ret == -1:
            self.logger.error.assert_called()
        return ret

    def test_user_cert_without_ca_cert(self):
        # rootCA was never run, so there is no CA to sign with
        self.assertEqual(self.run_cmd("userCERT"), -1)
        self.assertFalse(os.path.exists(self.user_cert))

    def test_user_cert_without_ca_key(self):
        self.assertIsNone(self.run_cmd("rootCA"))
        os.remove(self.ca_key)
        self.assertEqual(self.run_cmd("userCERT"), -1)
        self.assertFalse(os.path.exists(self.user_cert))

    def test_root_ca_unwritable_dir(self):
        # a regular file where the output directory should be
        with open(os.path.join(self.tmp.name, "not-a-dir"), "w"):
            pass
        self.cfg.set_option("tls_ca_dir",
                os.path.join(self.tmp.name, "not-a-dir", "rootCA"))
        self.assertEqual(self.run_cmd("rootCA"), -1)

    def test_user_cert_unwritable_dir(self):
        self.assertIsNone(self.run_cmd("rootCA"))
        with open(os.path.join(self.tmp.name, "not-a-dir"), "w"):
            pass
        self.cfg.set_option("tls_user_dir",
                os.path.join(self.tmp.name, "not-a-dir", "user"))
        self.assertEqual(self.run_cmd("userCERT"), -1)

    def test_declined_overwrite_is_not_an_error(self):
        self.assertIsNone(self.run_cmd("rootCA"))
        with open(self.ca_cert, "rb") as f:
            before = f.read()
        # ask, and answer "no"
        self.cfg.set_option("tls_ca_overwrite")
        with patch("builtins.input", return_value="n"):
            self.assertIsNone(self.run_cmd("rootCA"))
        with open(self.ca_cert, "rb") as f:
            self.assertEqual(f.read(), before)


@needs_cryptography
class TLSOverwriteOptionTests(TLSCertTestCase):
    """tls_ca_overwrite/tls_user_overwrite from the config file"""

    def setUp(self):
        super().setUp()
        self.assertIsNone(self.run_cmd("rootCA"))
        self.assertIsNone(self.run_cmd("userCERT"))

    def regenerated(self, cmd, path, option, value):
        with open(path, "rb") as f:
            before = f.read()
        self.cfg.set_option(option, value)
        with patch("builtins.input", side_effect=AssertionError("prompted")):
            self.assertIsNone(self.run_cmd(cmd))
        with open(path, "rb") as f:
            return f.read() != before

    def test_no_keeps_the_files(self):
        for value in ("no", "n", "false", "0"):
            self.assertFalse(self.regenerated("rootCA", self.ca_cert,
                    "tls_ca_overwrite", value), value)
            self.assertFalse(self.regenerated("userCERT", self.user_cert,
                    "tls_user_overwrite", value), value)

    def test_yes_overwrites(self):
        # the docs say "y"; "yes" is used in the examples
        for value in ("y", "yes", "true", "1"):
            self.assertTrue(self.regenerated("rootCA", self.ca_cert,
                    "tls_ca_overwrite", value), value)
            self.assertTrue(self.regenerated("userCERT", self.user_cert,
                    "tls_user_overwrite", value), value)


if __name__ == "__main__":
    unittest.main()
