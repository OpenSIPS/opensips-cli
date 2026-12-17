import hashlib
import unittest
from unittest.mock import Mock, patch

from opensipscli.db import make_url
from opensipscli.modules.mi import mi
from opensipscli.modules.user import user


class UserPasswordTests(unittest.TestCase):
    def check_password_fields(self, version, plain_text, expected):
        module = user()
        db = Mock()
        db.entry_exists.side_effect = [False, True]
        identity = {'username': 'alice', 'domain': 'example.org'}
        params = ['alice@example.org', 'new-password']
        with patch.object(module, 'user_db_connect', return_value=(db, version)), \
                patch('opensipscli.modules.user.cfg.getBool', return_value=plain_text):
            module.do_add(params)
            module.do_password(params)
        db.insert.assert_called_once_with('subscriber', dict(identity, **expected))
        db.update.assert_called_once_with('subscriber', expected, identity)

    def test_modern_password_fields(self):
        data = b'alice:example.org:new-password'
        try:
            sha512t256 = hashlib.new('sha512-256', data).hexdigest()
        except ValueError:
            sha512t256 = ''
        self.check_password_fields('3.2+', False, {
            'password': '',
            'ha1': hashlib.md5(data).hexdigest(),
            'ha1_sha256': hashlib.sha256(data).hexdigest(),
            'ha1_sha512t256': sha512t256,
        })

    def test_legacy_password_fields(self):
        self.check_password_fields('3.1', True, {
            'password': 'new-password',
            'ha1': hashlib.md5(b'alice:example.org:new-password').hexdigest(),
            'ha1b': hashlib.md5(b'alice@example.org:example.org:new-password').hexdigest(),
        })

class OpenSIPSCLIUnitTests(unittest.TestCase):
    def testMIAliasUsesCanonicalCommand(self):
        module = mi()
        module.aliases = {'alias': 'canonical'}

        with patch('opensipscli.modules.mi.comm.execute', return_value=None) as execute:
            result = module.__invoke__('alias', ['key=value'], [])

        self.assertEqual(result, -1)
        execute.assert_called_once_with('canonical', {'key': 'value'})

    def testMIAliasesSkippedWithoutWhichAliases(self):
        module = mi()
        which = ['which', 'version', 'get_statistics']

        with patch('opensipscli.modules.mi.comm.execute',
                   return_value=which) as execute:
            module.__get_methods__()
            aliases = module.__get_aliases__()

        self.assertEqual(aliases, {})
        execute.assert_called_once_with('which')

    def testMIAliasesLoadedReusingWhich(self):
        module = mi()
        replies = {
            'which': ['core:which', 'core:which_aliases', 'core:version'],
            'which_aliases': [{'alias': 'version', 'command': 'core:version'}],
        }

        with patch('opensipscli.modules.mi.comm.execute',
                   side_effect=lambda cmd, *a, **kw: replies[cmd]) as execute:
            module.__get_methods__()
            aliases = module.__get_aliases__()

        self.assertEqual(aliases, {'version': 'core:version'})
        self.assertEqual([c.args[0] for c in execute.call_args_list],
                         ['which', 'which_aliases'])

    def testMakeURL(self):
        u = make_url('x://')
        assert repr(u) == 'x://'
        assert u.drivername == 'x'
        assert all(a is None for a in
            (u.username, u.password, u.host, u.port, u.database))

        u.database = 'db'
        assert repr(u) == str(u) == 'x:///db'

        u.port = 12
        assert repr(u) == str(u) == 'x://:12/db'

        u.host = 'host'
        assert repr(u) == str(u) == 'x://host:12/db'

        u.password = 'pass'
        assert repr(u) == str(u) == 'x://host:12/db'

        u.username = 'user'
        assert repr(u) == 'x://user:***@host:12/db'
        assert str(u) == 'x://user:pass@host:12/db'

        u = make_url('mysql://opensips:opensipsrw@localhost/opensips')
        assert repr(u) == 'mysql://opensips:***@localhost/opensips'
        assert str(u) == 'mysql://opensips:opensipsrw@localhost/opensips'

        u = make_url('mysql://opensips:opensipsrw@localhost')
        assert repr(u) == 'mysql://opensips:***@localhost'
        assert str(u) == 'mysql://opensips:opensipsrw@localhost'

        u = make_url('mysql://root@localhost')
        assert repr(u) == 'mysql://root@localhost'
        assert str(u) == 'mysql://root@localhost'


if __name__ == "__main__":
    unittest.main()
