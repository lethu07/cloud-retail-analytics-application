"""Test isolation is established BEFORE app import; normal forms use real CSRF.
Inherited operator/local database URLs must never reach a destructive fixture.
"""
import os
import sys
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit, unquote
os.environ["APP_ENV"] = "testing"
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SECRET_KEY"] = "local-tests-only-secret"
os.environ.pop("WEBSITE_SITE_NAME", None)
os.environ['LOGIN_RATE_LIMIT_STORAGE_URI'] = 'memory://'

# A process-wide second barrier covers direct sqlite3 and accidental future
# engines, not just the Flask URL. Tests may use only memory or scratch databases.
_TEST_ROOT = (Path(__file__).resolve().parents[1] / '.test-artifacts').resolve()
def _test_io_guard(event, args):
    if event == 'open' and os.environ.get('RETAIL_SKIP_ORIGINAL_DATA_TESTS') == '1':
        if isinstance(args[0], (str, bytes, os.PathLike)):
            original_root = _TEST_ROOT.parent / 'The_Complete_Retail_Journey_Sample'
            candidate = Path(os.fsdecode(args[0])).resolve()
            if candidate.suffix.lower() == '.csv' and candidate.is_relative_to(original_root):
                raise RuntimeError('CI tests refuse original dataset access; mark original-data acceptance explicitly.')
    if event == 'sqlite3.connect':
        value = os.fsdecode(args[0])
        if value == ':memory:':
            return
        if value.startswith('file:'):
            value = unquote(urlsplit(value).path)
        if not value or not Path(value).resolve().is_relative_to(_TEST_ROOT):
            raise RuntimeError('Tests refuse SQLite access outside .test-artifacts or memory.')
    elif event == 'socket.connect':
        raise RuntimeError('Automated tests refuse network connections, including production databases.')
sys.addaudithook(_test_io_guard)

_original_sqlite_connect = sqlite3.connect
def _scratch_connect(*args, **kwargs):
    connection = _original_sqlite_connect(*args, **kwargs)
    # Authorizers can be installed only after Connection.__init__ completes.
    connection.set_authorizer(lambda operation, *details: sqlite3.SQLITE_DENY if operation == sqlite3.SQLITE_ATTACH else sqlite3.SQLITE_OK)
    return connection
sqlite3.connect = sqlite3.dbapi2.connect = _scratch_connect

from sqlalchemy import event
from sqlalchemy.engine import Engine

def _test_sqlalchemy_guard(dialect, connection_record, connection_args, connection_kwargs):
    # Native ODBC connections bypass Python's socket audit event.
    if dialect.name != 'sqlite':
        raise RuntimeError('Tests refuse non-SQLite database connections before DBAPI connect.')

event.listen(Engine, 'do_connect', _test_sqlalchemy_guard)
from flask.testing import FlaskClient


def ensure_isolated(app):
    with app.app_context():
        engine = app.extensions['sqlalchemy'].engine
        if app.config.get('SQLALCHEMY_DATABASE_URI') != 'sqlite://' or str(engine.url) != 'sqlite://':
            raise RuntimeError('Tests refuse a non-isolated application database; import the isolation helper before src.app.')


class CSRFClient(FlaskClient):
    def post(self, path, *args, **kwargs):
        # Upload tests already supply tokens and deliberately test missing/bad ones.
        if path != '/upload':
            self.get('/')
            with self.session_transaction() as session:
                token=session.get('csrf_token')
            data=dict(kwargs.get('data') or {})
            if token:data.setdefault('csrf_token',token)
            kwargs['data']=data
        return super().post(path,*args,**kwargs)


def csrf_client(app):
    ensure_isolated(app)
    return CSRFClient(app,app.response_class,use_cookies=True)
