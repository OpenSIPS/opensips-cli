#!/usr/bin/env python3
##
## This file is part of OpenSIPS CLI
## (see https://github.com/OpenSIPS/opensips-cli).
##
## This program is free software: you can redistribute it and/or modify
## it under the terms of the GNU General Public License as published by
## the Free Software Foundation, either version 3 of the License, or
## (at your option) any later version.
##
## This program is distributed in the hope that it will be useful,
## but WITHOUT ANY WARRANTY; without even the implied warranty of
## MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
## GNU General Public License for more details.
##
## You should have received a copy of the GNU General Public License
## along with this program. If not, see <http://www.gnu.org/licenses/>.
##

from opensipscli.logger import logger
from opensipscli.config import cfg
import re
import importlib.util
from urllib.parse import quote, unquote

try:
    import sqlalchemy
    from sqlalchemy import Column, Date, Integer, String, Boolean, text
    try:
        from sqlalchemy.orm import declarative_base  # SA 1.4+
    except ImportError:
        # keep this for Debian Bullseye, which still has SA 1.3 in stable
        from sqlalchemy.ext.declarative import declarative_base  # SA 1.3
    from sqlalchemy.orm import sessionmaker, deferred

    # for now, we use our own make_url(), since Alchemy API is highly unstable
    #  (https://github.com/OpenSIPS/opensips-cli/issues/85)
    #from sqlalchemy.engine.url import make_url

    sqlalchemy_available = True
    sqlalchemy_import_error = None
    logger.debug("SQLAlchemy version: %s", sqlalchemy.__version__)
    # always use the vendored shim — the system sqlalchemy-utils package
    # varies a lot across distros (0.36.x ships broken database_exists for
    # PostgreSQL on Bullseye; 0.41.x is required for SA 2.0); the shim is
    # tested against SA 1.3–2.0 and behaves consistently
    from opensipscli.libs import sqlalchemy_utils
except ImportError as e:
    # keep the cause around so callers can report it when the database
    # is actually needed
    logger.info("sqlalchemy not available: %s", e)
    sqlalchemy_available = False
    sqlalchemy_import_error = e

try:
    import pymysql
    pymysql.install_as_MySQLdb()
except ImportError:
    # only needed for mysql:// URLs; the other backends work without it
    pass

SUPPORTED_BACKENDS = [
    "mysql",
    "postgresql",
    "sqlite",
    "oracle",
]

# drivers to try, in order, when a URL names no driver and SQLAlchemy's
# default one is not installed (SQLAlchemy 2.1 defaults to psycopg, while
# most distributions ship psycopg2)
DRIVER_FALLBACKS = {
    "postgresql": ["psycopg2", "psycopg", "pg8000"],
}

# what to install when no driver is available
DRIVER_HINTS = {
    "postgresql": "psycopg2 (e.g. the python3-psycopg2 package) or psycopg",
    "mysql": "PyMySQL (e.g. the python3-pymysql package)",
}

def module_installed(name):
    """
    tells whether a Python module can be imported, without importing it
    """
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False

"""
SQLAlchemy: Classes for ORM handling
"""
if sqlalchemy_available:
    Base = declarative_base()
    
    class Roles(Base):
        """
        Postgres: Roles database
        """
        __tablename__ = 'pg_roles'
    
        oid = Column(Integer, primary_key=True)
        rolname = Column(String)
        rolsuper = deferred(Column(Boolean), group='options')
        rolinherit = deferred(Column(Boolean), group='options')
        rolcreaterole = deferred(Column(Boolean), group='options')
        rolcreatedb = deferred(Column(Boolean), group='options')
        rolcanlogin = deferred(Column(Boolean), group='options')
        rolreplication = deferred(Column(Boolean), group='options')
        rolconnlimit = deferred(Column(Integer))
        rolpassword = Column(String)
        rolvaliduntil = deferred(Column(Date))
        rolbypassrls = deferred(Column(Boolean))
        rolconfig = deferred(Column(String))
    
        def __repr__(self):
            """
            returns a string from an arbitrary object
            """
            return self.shape

class osdbError(Exception):
    """
    OSDB: error handler
    """
    pass

class osdbConnectError(osdbError):
    """
    OSDB: connection error handler
    """
    pass

class osdbArgumentError(osdbError):
    """
    OSDB: argument error handler
    """
    pass

class osdbNoSuchModuleError(osdbError):
    """
    OSDB: module error handler
    """
    pass

class osdbModuleAlreadyExistsError(osdbError):
    """
    OSDB: module error handler
    """
    pass

class osdbAccessDeniedError(osdbError):
    """
    OSDB: module error handler
    """
    pass

class osdbDriverError(osdbError):
    """
    OSDB: the Python driver of the database is not installed
    """
    pass

def split_url_query(url):
    """
    split a DB URL into the URL without its query string and the query
    string (None if there is none), e.g. TLS options: "...?ssl_ca=/ca.pem"
    """
    scheme, sep, rest = url.partition('://')
    if not sep:
        return url, None
    slash = rest.find('/')
    authority = rest if slash < 0 else rest[:slash]
    # a '?' before the host belongs to the password
    q = authority.find('?', authority.rfind('@') + 1)
    if q < 0 and slash >= 0:
        q = rest.find('?', slash)
    if q < 0:
        return url, None
    return scheme + sep + rest[:q], rest[q + 1:]

class DBURL(object):
    @staticmethod
    def escape_pass(pwd):
        for sym in ('@', '/'): # special symbols accepted in password
            pwd = pwd.replace(sym, '%{:02X}'.format(ord(sym)))
        return pwd

    def __init__(self, url):
        url, self.query = split_url_query(url)
        arr = url.split('://')
        self.drivername = arr[0].strip()

        if len(arr) != 2 or not self.drivername:
            raise Exception('Failed to parse RFC 1738 URL')

        self.username = None
        self.password = None
        self.host = None
        self.port = None
        self.database = None

        url = arr[1].strip()
        if not url:
            return

        arr = url.split('/')
        if len(arr) > 1:
            self.database = "/".join(arr[1:]).strip()
        url = arr[0].strip()

        arr = url.split('@')
        if len(arr) > 1:
            # handle user + password
            upass = '@'.join(arr[:-1]).strip().split(':')
            self.username = upass[0].strip()
            if len(upass) > 1:
                self.password = self.escape_pass(":".join(upass[1:]).strip())
            url = arr[-1].strip()
        else:
            url = arr[0].strip()

        # handle host + port
        arr = url.strip().split(':')
        self.host = arr[0].strip()
        if len(arr) > 1:
            self.port = int(arr[1].strip())

    def __repr__(self):
        return "{}://{}{}{}{}{}{}{}".format(
            self.drivername,
            self.username or "",
            ":***" if self.username != None and self.password != None else "",
            "@" if self.username != None else "",
            self.host or "",
            ":" + str(self.port) if self.port != None else "",
            "/" + self.database if self.database != None else "",
            "?" + self.query if self.query != None else "")

    def __str__(self):
        return "{}://{}{}{}{}{}{}{}".format(
            self.drivername,
            self.username or "",
            ":" + self.password if self.username != None and self.password != None else "",
            "@" if self.username != None else "",
            self.host or "",
            ":" + str(self.port) if self.port != None else "",
            "/" + self.database if self.database != None else "",
            "?" + self.query if self.query != None else "")


def make_url(url_string):
    return DBURL(url_string)

class osdb(object):
    """
    Class: object store database
    """
    def __init__(self, db_url, db_name):
        """
        constructor
        """
        # SQLAlchemy ends the password at the first '@', so encode the ones
        # in it (only then: our URL parser does not know of IPv6 hosts)
        if db_url.count('@') > 1:
            db_url = str(make_url(db_url))
        db_url = osdb.with_available_driver(db_url)
        if osdb.get_dialect(db_url) == "postgresql" and db_name:
            # without a database, Postgres connects to the one named after
            # the user, which rarely exists: use the one we work with
            base = split_url_query(db_url)[0]
            at = base.find('@')
            if at >= 0 and base.find('/', at) < 0:
                db_url = osdb.set_url_db(db_url, db_name)
        self.db_url = db_url
        self.db_name = db_name
        self.dialect = osdb.get_dialect(db_url)
        self.Session = sessionmaker()
        self.__engine = None
        self.__conn = None

	    # TODO: do this only for SQLAlchemy
        try:
            if self.dialect == "sqlite":
                # SQLite only got the AUTOCOMMIT isolation level in SA 1.3.16;
                # older versions (EL8 ships 1.3.2) reject it with ArgumentError.
                # Setting the pysqlite isolation_level to None gives the same
                # autocommit behaviour on every supported SA version.
                self.__engine = sqlalchemy.create_engine(
                        db_url, connect_args={'isolation_level': None})
            else:
                self.__engine = sqlalchemy.create_engine(
                        db_url, isolation_level='AUTOCOMMIT')

            logger.debug("connecting to %s", db_url)
            self.__conn = self.__engine.connect()
            # connect the Session object to our engine
            self.Session.configure(bind=self.__engine)
            # instantiate the Session object
            self.__session = self.Session()
        except sqlalchemy.exc.OperationalError as se:
            if self.dialect == "mysql":
                try:
                    if int(se.args[0].split(",")[0].split("(")[2]) in [
                            2006, # MySQL
                            1698, # MariaDB "Access Denied"
                            1044, # MariaDB "DB Access Denied"
                            1045, # MariaDB "Access Denied (Using Password)"
                            ]:
                        raise osdbAccessDeniedError
                except osdbAccessDeniedError:
                    raise
                except:
                    logger.error("unexpected parsing exception")
            elif self.dialect == "postgresql" and \
                    (("authentication" in se.args[0] and "failed" in se.args[0]) or \
                     ("no password supplied" in se.args[0])):
                raise osdbAccessDeniedError

            # the driver's reason (e.g. a TLS certificate that does not
            # verify); it names the server, not the password
            reason = " ".join(str(getattr(se, "orig", None) or "").split())
            raise osdbError("unable to connect to the database" +
                    (": " + reason if reason else ""))
        except sqlalchemy.exc.NoSuchModuleError:
            raise osdbError("cannot handle {} dialect".
                    format(self.dialect))
        except sqlalchemy.exc.ArgumentError:
            raise osdbArgumentError("bad DB URL: {}".format(
                self.db_url))
        except ImportError as e:
            # the driver SQLAlchemy uses for this URL is not installed
            logger.error("cannot use the '%s' database: %s", self.dialect, e)
            hint = DRIVER_HINTS.get(self.dialect)
            if hint:
                logger.error("install %s", hint)
            raise osdbDriverError(str(e))

    @staticmethod
    def sqlite_db_url(db_url, db_name):
        """
        the URL of an SQLite database: the file named in the URL, if there is
        one, otherwise a file named after the database (in the current dir)
        """
        url = make_url(db_url)
        if url.database:
            return db_url
        return 'sqlite:///' + db_name + \
                ('?' + url.query if url.query is not None else '')

    @staticmethod
    def default_driver_available(scheme):
        """
        tells whether the driver SQLAlchemy uses by default for a URL scheme
        (e.g. 'postgresql') is installed
        """
        try:
            dialect = sqlalchemy.engine.url.make_url(scheme + "://").get_dialect()
            import_dbapi = getattr(dialect, "import_dbapi", None) or dialect.dbapi
            import_dbapi()
        except ImportError:
            return False
        except Exception:
            # anything else is reported when the engine is created
            pass
        return True

    @staticmethod
    def with_available_driver(db_url):
        """
        if a URL names no driver and SQLAlchemy's default one is missing,
        use an installed one instead (e.g. postgresql+psycopg2://)
        """
        scheme, sep, rest = db_url.partition("://")
        if not sep or "+" in scheme or scheme not in DRIVER_FALLBACKS:
            return db_url
        if osdb.default_driver_available(scheme):
            return db_url
        for driver in DRIVER_FALLBACKS[scheme]:
            if not module_installed(driver):
                continue
            try:
                # make sure this SQLAlchemy knows the driver
                sqlalchemy.engine.url.make_url(
                        "{}+{}://".format(scheme, driver)).get_dialect()
            except Exception:
                continue
            logger.debug("using the '%s' driver for '%s'", driver, scheme)
            return "{}+{}://{}".format(scheme, driver, rest)
        return db_url

    def alter_role(self, role_name, role_options=None, role_password=None):
        """
        alter attributes of a role object
        """
        # TODO: is any other dialect using the "role" concept?
        if self.dialect != "postgresql":
            return False

        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")
            return False

        if not role_options is None:
            sqlcmd = "ALTER ROLE {} WITH {}".format(role_name, role_options)
            msg = "Alter role '{}' with options '{}'". \
                format(role_name, role_options, self.db_name)
        if not role_password is None:
            sqlcmd  += " PASSWORD '{}'".format(role_password)
            msg += " and password '********'"
        msg += " on database '{}'".format(self.db_name)
        try:
            result = self.__conn.execute(text(sqlcmd))
            if result:
                logger.info( "{} was successful".format(msg))
        except:
            logger.error("%s failed", msg)
            return False
        return

    def connect(self, db_name=None):
        """
        connect to database
        """
        if db_name is not None:
            self.db_name = db_name
            # TODO: do this only for SQLAlchemy

        try:
            if self.dialect == "postgresql":
                self.db_url = self.set_url_db(self.db_url, self.db_name)
                if sqlalchemy_utils.database_exists(self.db_url) is True:
                    engine = sqlalchemy.create_engine(self.db_url, isolation_level='AUTOCOMMIT')
                    if self.__conn:
                        self.__conn.close()
                    self.__conn = engine.connect()
                    # connect the Session object to our engine
                    self.Session.configure(bind=self.__engine)
                    # instantiate the Session object
                    self.session = self.Session()
                    logger.debug("connected to database URL '%s'", self.db_url)
            elif self.dialect != "sqlite":
                self.__conn.execute(text("USE {}".format(self.db_name)))
        except Exception as e:
            logger.error("failed to connect to %s", self.db_url)
            logger.error(e)
            return False

        return True

    def create(self, db_name=None):
        """
        create a database object
        """
        if db_name is None:
            db_name = self.db_name
        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")

        logger.debug("Create Database '%s' for dialect '%s' ...",
                     self.db_name, self.dialect)

        # all good - it's time to create the database
        if self.dialect == "postgresql":
            try:
                self.__conn.execute(text("CREATE DATABASE {}".format(self.db_name)))
            except sqlalchemy.exc.OperationalError as se:
                logger.error("cannot create database: {}!".format(se))
                return False
        elif self.dialect != "sqlite":
            self.__conn.execute(text("CREATE DATABASE {}".format(self.db_name)))

        logger.debug("success")
        return True

    def create_module(self, import_file):
        """
        create a module object
        """
        self.exec_sql_file(import_file)

    def ensure_user(self, db_url):
        url = make_url(db_url)
        if url.password is None:
            logger.error("database URL does not include a password")
            return False
        # the URL holds the password encoded (e.g. '@' as %40)
        password = unquote(url.password)

        if url.drivername.lower().split('+')[0] == "mysql":
            # the host the user may connect from: any ('%') by default
            host = cfg.get("database_user_host") \
                    if cfg.exists("database_user_host") else "%"
            if "'" in host or "\\" in host:
                logger.error("bad database_user_host: %s", host)
                return False
            account = "'{}'@'{}'".format(url.username, host)
            if host == "%" and password == "opensipsrw":
                logger.warning("MySQL user '%s' can connect from any host with "
                        "the default password: use another password or set "
                        "database_user_host (e.g. to localhost)", url.username)

            sqlcmd = "CREATE USER IF NOT EXISTS {} IDENTIFIED BY '{}'".format(
                        account, password)
            try:
                result = self.__conn.execute(text(sqlcmd))
                if result:
                    logger.info("created user '%s'", url.username)
            except:
                logger.error("failed to create user '%s'", url.username)
                return False

            if url.username == 'root':
                logger.debug("skipping password change for root user")
            else:
                """
                Query compatibility facts when changing a MySQL user password:
                 - SET PASSWORD syntax has diverged between MySQL and MariaDB
                 - ALTER USER syntax is not supported in MariaDB < 10.2
                """

                # try MariaDB syntax first
                sqlcmd = "SET PASSWORD FOR {} = PASSWORD('{}')".format(
                            account, password)
                try:
                    result = self.__conn.execute(text(sqlcmd))
                    if result:
                        logger.info("set password '%s%s%s' for '%s' (MariaDB)",
                            password[0] if len(password) >= 1 else '',
                            (len(password) - 2) * '*',
                            password[-1] if len(password) >= 2 else '',
                            url.username)
                except sqlalchemy.exc.ProgrammingError as se:
                    try:
                        if int(se.args[0].split(",")[0].split("(")[2]) == 1064:
                            # syntax error!  OK, now try Oracle MySQL syntax
                            sqlcmd = "ALTER USER {} IDENTIFIED BY '{}'".format(
                                        account, password)
                            result = self.__conn.execute(text(sqlcmd))
                            if result:
                                logger.info("set password '%s%s%s' for '%s' (MySQL)",
                                    password[0] if len(password) >= 1 else '',
                                    (len(password) - 2) * '*',
                                    password[-1] if len(password) >= 2 else '',
                                    url.username)
                    except:
                        logger.exception("failed to set password for '%s'", url.username)
                        return False
                except:
                    logger.exception("failed to set password for '%s'", url.username)
                    return False

            sqlcmd = "GRANT ALL ON {}.* TO {}".format(self.db_name, account)
            try:
                result = self.__conn.execute(text(sqlcmd))
                if result:
                    logger.info("granted access to user '%s' on DB '%s'",
                                url.username, self.db_name)
            except:
                logger.exception("failed to grant access to '%s' on DB '%s'",
                                url.username, self.db_name)
                return False

            sqlcmd = "FLUSH PRIVILEGES"
            try:
                result = self.__conn.execute(text(sqlcmd))
                logger.info("flushed privileges")
            except:
                logger.exception("failed to flush privileges")
                return False

        elif url.drivername.lower().split('+')[0] == "postgresql":
            if not self.exists_role(url.username):
                logger.info("creating role %s", url.username)
                if not self.create_role(url.username, password):
                    logger.error("failed to create role %s", url.username)

            self.create_role(url.username, password, update=True)

            sqlcmd = "GRANT ALL PRIVILEGES ON DATABASE {} TO {}".format(
                        self.db_name, url.username)
            logger.info(sqlcmd)

            try:
                result = self.__conn.execute(text(sqlcmd))
                if result:
                    logger.debug("... OK")
            except:
                logger.error("failed to grant ALL to '%s' on db '%s'",
                        url.username, self.db_name)
                return False

        return True

    def create_role(self, role_name, role_password, update=False,
                    role_options="NOCREATEDB NOCREATEROLE LOGIN"):
        """
        create a role object (PostgreSQL specific)
        """
        # TODO: is any other dialect using the "role" concept?
        if self.dialect != "postgresql":
            return False

        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")

        if update:
            sqlcmd = "ALTER USER {} WITH PASSWORD '{}' {}".format(
                    role_name, role_password, role_options)
        else:
            sqlcmd = "CREATE ROLE {} WITH {} PASSWORD '{}'".format(
                    role_name, role_options, role_password)
        logger.info(sqlcmd)

        try:
            result = self.__conn.execute(text(sqlcmd))
            if result:
                logger.info("role '{}' with options '{}' created".
                    format(role_name, role_options))
        except Exception as e:
            logger.exception(e)
            logger.error("creation of new role '%s' with options '%s' failed",
                    role_name, role_options)
            return False
        return result

    def delete(self, table, filter_keys=None):
        """
        delete a table object from a database
        """
        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")

        where_str, params = self.get_where(filter_keys)
        statement = "DELETE FROM {}{}".format(table, where_str)
        try:
            self.__conn.execute(text(statement), params)
        except sqlalchemy.exc.SQLAlchemyError as ex:
            logger.error("cannot execute query: {}".format(statement))
            logger.error(ex)
            return False
        return True

    def destroy(self):
       """
       destructor of a database object
       """
       # TODO: do this only for SQLAlchemy
       if not self.__conn:
            return
       self.__conn.close()

    def drop(self):
        """
        drop a database object
        """
        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")
        if self.dialect != "sqlite":
            database_url = self.set_url_db(self.db_url, self.db_name)
        else:
            database_url = osdb.sqlite_db_url(self.db_url, self.db_name)
        try:
            sqlalchemy_utils.drop_database(database_url)
            logger.debug("database '%s' dropped", self.db_name)
            return True
        except sqlalchemy.exc.NoSuchModuleError as me:
            logger.error("cannot check if database {} exists: {}".
                    format(self.db_name, me))
            raise osdbError("cannot handle {} dialect".
                    format(self.dialect)) from None

    def drop_role(self, role_name):
        """
        drop a role object (PostgreSQL specific)
        """
        # TODO: is any other dialect using the "role" concept?
        if self.dialect != "postgresql":
            return False

        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")
            return False

        logger.debug("Role '%s' will be dropped", role_name)

        sqlcmd = "DROP ROLE IF EXISTS {}".format(role_name)
        try:
            result = self.__conn.execute(text(sqlcmd))
            if result:
                logger.debug("Role '%s' dropped", role_name)
        except:
            logger.error("dropping role '%s' failed", role_name)
            return False
        return

    def entry_exists(self, table, constraints):
        """
        check for existence of table constraints
        """
        ret = self.find(table, "count(*)", constraints)
        if ret and ret.first()[0] != 0:
            return True
        return False

    def exec_sql_file(self, sql_file):
        """
        deploy given sql file
        """
        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")

        with open(sql_file, 'r') as f:
            if sql_file.endswith("-migrate.sql"):
                try:
                    sql = f.read()

                    # the DELIMITER thingies are only useful to mysql shell client
                    sql = re.sub(r'DELIMITER .*\n', '', sql)
                    sql = re.sub(r'\$\$', ';', sql)

                    # DROP/CREATE PROCEDURE statements seem to only work separately
                    sql = re.sub(r'DROP PROCEDURE .*\n', '', sql)

                    self.__conn.execute(text(sql))
                except sqlalchemy.exc.IntegrityError as ie:
                    raise osdbError("cannot deploy {} file: {}".
                            format(sql_file, ie)) from None
            else:
                for sql in f.read().split(";"):
                    sql = sql.strip()
                    if not sql:
                        continue
                    try:
                        self.__conn.execute(text(sql))
                    except sqlalchemy.exc.IntegrityError as ie:
                        raise osdbModuleAlreadyExistsError(
                            "cannot deploy {} file: {}".format(sql_file, ie)) from None

    def exists(self, db=None):
        """
        check for existence of a database object
        """
        check_db = db if db is not None else self.db_name
        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            return False

        if self.dialect != "sqlite":
            database_url = self.set_url_db(self.db_url, check_db)
        else:
            database_url = osdb.sqlite_db_url(self.db_url, check_db)

        logger.debug("check database URL '{}'".format(database_url))

        try:
            if sqlalchemy_utils.database_exists(database_url):
                logger.debug("DB '{}' exists".format(check_db))
                return True
        except sqlalchemy.exc.NoSuchModuleError as me:
            logger.error("cannot check if database {} exists: {}".
                    format(check_db, me))
            raise osdbError("cannot handle {} dialect".
                    format(self.dialect)) from None

        logger.debug("DB does not exist")
        return False

    def exists_role(self, role_name=None):
        """
        check for existence of a role object (PostgreSQL specific)
        """
        # TODO: is any other dialect using the "role" concept?
        if self.dialect != "postgresql":
            return False

        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")
            return False

        if role_name is None:
            role_name = 'opensips'

        filter_args = {'rolname': role_name}
        logger.debug("filter argument: '%s'", filter_args)

        role_count = self.__session.query(Roles).\
                filter_by(**filter_args).\
                count()
        logger.debug("Number of matching role instances: '%s'", role_count)

        if role_count >= 1:
            logger.debug("Role instance '%s' exists", role_name)
            return True
        else:
            logger.debug("Role instance '%s' does not exist", role_name)
            return False

    def find(self, table, fields, filter_keys):
        """
        match fields in a given table
        """
       # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")
        if not fields:
            fields = ['*']
        elif type(fields) != list:
            fields = [ fields ]

        where_str, params = self.get_where(filter_keys)
        statement = "SELECT {} FROM {}{}".format(
                ", ".join(fields),
                table,
                where_str)
        try:
            result = self.__conn.execute(text(statement), params)
        except sqlalchemy.exc.SQLAlchemyError as ex:
            logger.error("cannot execute query: {}".format(statement))
            logger.error(ex)
            return None
        return result

    def get_dialect(url):
        """
        extract database dialect from an url
        """
        return url.split('://')[0].split('+')[0]

    def get_where(self, filter_keys):
        """
        construct a sql 'where clause' from given filter keys, along with
        the parameters to bind to it
        """
        if not filter_keys:
            return "", {}

        where_str = ""
        params = {}
        for i, (k, v) in enumerate(filter_keys.items()):
            where_str += " AND {} = :w{}".format(k, i)
            params["w{}".format(i)] = v
        return " WHERE " + where_str[5:], params

    def get_role(self, role_name="opensips"):
        """
        get attributes of a role object (PostgreSQL specific)
        """
        # TODO: is any other dialect using the "role" concept?
        if self.dialect != "postgresql":
            return False

        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")
            return False

        # query elements for the given role
        role_element = self.__session.query(Roles).\
            filter(Roles.rolname == role_name).all()

        # create a dictionary and output the key-value pairs
        for row in role_element:
            #print ("role: ", row.rolname, "(password:", row.rolpassword, "canlogin:", row.rolcanlogin, ")")
            dict = self.row2dict(row)
        for key in sorted(dict, key=lambda k: dict[k], reverse=True):
            print (key + ": " + dict[key])
        logger.debug("role_elements: %s", dict)

    def grant_db_options(self, role_name, on_statement, privs="ALL PRIVILEGES"):
        """
        assign attributes to a role object (PostgreSQL specific)
        """
        # TODO: is any other dialect using the "role" concept?
        if self.dialect != "postgresql":
            return False

        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")
        
        sqlcmd = "GRANT {} {} TO {}".format(privs, on_statement, role_name)
        logger.info(sqlcmd)

        try:
            self.__conn.execute(text(sqlcmd))
        except Exception as e:
            logger.exception(e)
            logger.error("failed to grant '%s' '%s' to '%s'", privs, on_statement, role_name)
            return False

        return True
    
    def grant_public_schema(self, role_name):
        self.grant_db_options(role_name, "ON SCHEMA public")

    def grant_table_options(self, role, table, privs="ALL PRIVILEGES"):
        self.grant_db_options(role, "ON TABLE {}".format(table))

    def has_sqlalchemy():
        """
        check for usability of the SQLAlchemy modules
        """
        return sqlalchemy_available

    def has_dialect(dialect):
        """
        check for support of a given database dialect via SQLAlchemy
        """
        # TODO: do this only for SQLAlchemy
        if not sqlalchemy_available:
            return False
        try:
            sqlalchemy.create_engine('{}://'.format(dialect))
        except sqlalchemy.exc.NoSuchModuleError:
            return False
        except Exception:
            # dialect is known to SQLAlchemy but its default DBAPI is not
            # installed (e.g. MySQLdb when only PyMySQL is available);
            # a compatible driver is still usable via the +driver URL syntax
            pass
        return True

    def unusable_reasons(db_url=None, param="database_url"):
        """
        explain why the database cannot be used: returns None if it can, or
        the messages to show the user (never the URL, it may hold a password)
        """
        if not sqlalchemy_available:
            return ["SQLAlchemy could not be imported: {}".format(
                        sqlalchemy_import_error),
                    "install SQLAlchemy (e.g. the python3-sqlalchemy package)"]
        if db_url is None:
            return None
        dialect = osdb.get_dialect(db_url)
        if osdb.has_dialect(dialect):
            return None
        reasons = ["SQLAlchemy does not know the '{}' database used in '{}'".
                    format(dialect, param)]
        if dialect == "postgres":
            reasons.append("use 'postgresql://' instead of 'postgres://'")
        return reasons

    def insert(self, table, keys):
        """
        insert values into table
        """
        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")

        cols = list(keys.keys())
        params = {"v{}".format(i): keys[k] for i, k in enumerate(cols)}
        statement = "INSERT INTO {} ({}) VALUES ({})".format(
                table, ", ".join(cols),
                ", ".join(":v{}".format(i) for i in range(len(cols))))
        try:
            result = self.__conn.execute(text(statement), params)
        except sqlalchemy.exc.SQLAlchemyError as ex:
            logger.error("cannot execute query: {}".format(statement))
            logger.error(ex)
            return False
        return result

    def migrate(self, proc_suffix, migrate_scripts, old_db, new_db, tables=[]):
        """
        migrate from source to destination database using SQL schema files
        @flavour: values should resemble: '2.4_to_3.0', '3.0_to_3.1'
        @sp_suffix: stored procedure name suffix, specific to each migration
        """

        if self.dialect != "mysql":
            logger.error("Table data migration is only supported for MySQL!")
            return

        proc_db_migrate = 'OSIPS_DB_MIGRATE_{}'.format(proc_suffix)
        proc_tb_migrate = 'OSIPS_TB_COPY_{}'.format(proc_suffix)

        self.connect(old_db)

        # separately drop DB/table migration stored procedures if already
        # present, since there are issues with multiple statements in 1 import
        try:
            self.__conn.execute(sqlalchemy.sql.text(
                "DROP PROCEDURE IF EXISTS {}".format(proc_db_migrate)).
                    execution_options(autocommit=True))

            self.__conn.execute(sqlalchemy.sql.text(
                "DROP PROCEDURE IF EXISTS {}".format(proc_tb_migrate)).
                    execution_options(autocommit=True))
        except:
            logger.exception("Failed to drop migration stored procedures!")

        for ms in migrate_scripts:
            logger.debug("Importing {}...".format(ms))
            self.exec_sql_file(ms)

        if tables:
            for tb in tables:
                logger.info("Migrating {} data... ".format(tb))
                try:
                    self.__conn.execute(sqlalchemy.sql.text(
                        "CALL {}.{}('{}', '{}', '{}')".format(
                            old_db, proc_tb_migrate, old_db, new_db, tb)))
                except Exception as e:
                    logger.exception(e)
                    logger.error("Failed to migrate '{}' table data, ".format(tb) +
                                    "see above errors!")
        else:
            try:
                self.__conn.execute(sqlalchemy.sql.text(
                    "CALL {}.{}('{}', '{}')".format(
                        old_db, proc_db_migrate, old_db, new_db)))
            except Exception as e:
                logger.exception(e)
                logger.error("Failed to migrate database!")

        print("Finished copying OpenSIPS table data " +
                "into database '{}'!".format(new_db))

    def row2dict(self, row):
        """
        convert SQL table row to python dict
        """
        dict = {}
        for column in row.__table__.columns:
            dict[column.name] = str(getattr(row, column.name))

        return dict

    def update(self, table, update_keys, filter_keys=None):
        """
        update table
        """
        # TODO: do this only for SQLAlchemy
        if not self.__conn:
            raise osdbError("connection not available")

        update_str = ""
        params = {}
        for i, (k, v) in enumerate(update_keys.items()):
            update_str += ", {} = :s{}".format(k, i)
            params["s{}".format(i)] = v
        where_str, where_params = self.get_where(filter_keys)
        params.update(where_params)
        statement = "UPDATE {} SET {}{}".format(table,
                update_str[2:], where_str)
        try:
            result = self.__conn.execute(text(statement), params)
        except sqlalchemy.exc.SQLAlchemyError as ex:
            logger.error("cannot execute query: {}".format(statement))
            logger.error(ex)
            return False
        return result


    @staticmethod
    def get_db_engine():
        if cfg.exists('database_admin_url'):
            engine = osdb.get_url_driver(cfg.get('database_admin_url'))
        elif cfg.exists('database_url'):
            engine = osdb.get_url_driver(cfg.get('database_url'))
        else:
            engine = "mysql"

        if engine not in SUPPORTED_BACKENDS:
            logger.error("bad database engine ({}), supported: {}".format(
                         engine, " ".join(SUPPORTED_BACKENDS)))
            return None
        return engine


    @staticmethod
    def get_db_host():
        if cfg.exists('database_admin_url'):
            return osdb.get_url_host(cfg.get('database_admin_url'))
        elif cfg.exists('database_url'):
            return osdb.get_url_host(cfg.get('database_url'))

        return "localhost"


    @staticmethod
    def set_url_db(url, db):
        """Force a given database @url string to include the given @db.

        Args:
            url (str): the URL to change the DB for.
            db (str): the name of the database to set.  If None, the database
                      part will be removed from the URL.
        """
        url, query = split_url_query(url)
        query = '?' + query if query is not None else ''

        at_idx = url.find('@')
        if at_idx < 0:
            logger.error("Bad database URL: {}, missing host part".format(url))
            return None

        db_idx = url.find('/', at_idx)
        if db_idx < 0:
            if db is None:
                return url + query
            return url + '/' + db + query
        else:
            if db is None:
                return url[:db_idx] + query
            return url[:db_idx+1] + db + query


    @staticmethod
    def set_url_driver(url, driver):
        return driver + url[url.find(':'):]


    @staticmethod
    def set_url_password(url, password):
        url = make_url(url)
        # a typed password is literal, so every special character (and '%')
        # must be encoded, unlike in a URL from the config file
        url.password = quote(password, safe='')
        return str(url)


    @staticmethod
    def set_url_host(url, host):
        url = make_url(url)
        url.host = host
        return str(url)


    @staticmethod
    def get_url_driver(url, capitalize=False):
        driver = make_url(url).drivername.lower().split('+')[0]
        if capitalize:
            capitalized = {
                'mysql': 'MySQL',
                'postgresql': 'PostgreSQL',
                'sqlite': 'SQLite',
                'oracle': 'Oracle',
                }
            return capitalized.get(driver, driver.capitalize())
        else:
            return driver


    @staticmethod
    def get_url_user(url):
        return make_url(url).username


    @staticmethod
    def get_url_pswd(url):
        return make_url(url).password


    @staticmethod
    def get_url_host(url):
        return make_url(url).host
