"""No network: actual Redis limiter Lua executes in a shared in-process emulator."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import sqlite3
import unittest
from unittest.mock import patch
from security_client import ensure_isolated
import fakeredis
import redis
from flask import Flask
from sqlalchemy import create_engine
from src.app import app
from src.configuration import settings
from src.login_throttling import install_login_throttling
ensure_isolated(app)


class IsolationBarrierTests(unittest.TestCase):
    def test_direct_and_sqlalchemy_working_database_connections_are_refused(self):
        path=Path(__file__).resolve().parents[1]/'instance/users.db'
        for database in (str(path),'file:'+str(path)+'?mode=ro'):
            with self.assertRaisesRegex(RuntimeError,'Tests refuse SQLite'):
                sqlite3.connect(database,uri=database.startswith('file:'))
        engine=create_engine('sqlite:///'+str(path))
        with self.assertRaisesRegex(RuntimeError,'Tests refuse SQLite'):
            engine.connect()
        engine.dispose()

    def test_non_sqlite_driver_is_refused_before_native_connect(self):
        engine=create_engine('sqlite://')
        engine.dialect.name='mssql'
        with self.assertRaisesRegex(RuntimeError,'non-SQLite'):
            engine.connect()
        engine.dispose()

    def test_each_module_independently_overrides_inherited_local_and_cloud_urls(self):
        root=Path(__file__).resolve().parents[1]
        urls=['sqlite:///'+str(root/'instance/users.db'),
              'mssql+pyodbc://placeholder:placeholder@database.example.invalid/db']
        for path in sorted(Path(__file__).parent.glob('test_*.py')):
            for url in urls:
                with self.subTest(module=path.stem,kind=url.split(':')[0]):
                    code=("import sys; sys.path.insert(0,'tests'); import "+path.stem+
                          "; from src.app import app; from security_client import ensure_isolated; ensure_isolated(app); assert app.config['LOGIN_RATE_LIMIT_STORAGE_URI']=='memory://'")
                    result=subprocess.run([sys.executable,'-B','-c',code],cwd=root,
                        env={**os.environ,'APP_ENV':'production','WEBSITE_SITE_NAME':'test-inherited-azure-setting',
                             'DATABASE_URL':url,'LOGIN_RATE_LIMIT_STORAGE_URI':'rediss://:placeholder@redis.example.invalid'},
                        capture_output=True,text=True,timeout=30)
                    self.assertEqual(result.returncode,0,'Each test import must force memory isolation without connecting.')

    def test_sqlite_attach_cannot_bypass_connection_guard(self):
        with sqlite3.connect(':memory:') as connection:
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute("ATTACH DATABASE ? AS working",(str(Path(__file__).resolve().parents[1]/'instance/users.db'),))

    def test_network_connection_is_refused_before_contacting_any_server(self):
        with socket.socket() as sock:
            with self.assertRaisesRegex(RuntimeError,'refuse network'):
                sock.connect(('192.0.2.1',1433))

    def test_every_test_module_imports_isolation_helper_before_app(self):
        for path in Path(__file__).parent.glob('test_*.py'):
            text=path.read_text()
            self.assertLess(text.index('from security_client import'),text.index('from src.app import'),path.name)


class LoginThrottleTests(unittest.TestCase):
    def setUp(self):
        self.server=fakeredis.FakeServer()
        self.clients=[]
        def connection(*args,**kwargs):
            client=fakeredis.FakeRedis(server=self.server);self.clients.append(client);return client
        self.factory=patch('redis.from_url',side_effect=connection);self.factory.start()
        self.apps=[];self.limiters=[];self.calls=[]
        for index in range(2):
            server=Flask('throttle-test-'+str(index))
            server.config.update(SECRET_KEY='shared-test-key',TESTING=True,PRODUCTION=True,
                                 LOGIN_RATE_LIMIT_STORAGE_URI='rediss://:placeholder@redis.example.invalid:6380/0',LOGIN_RATE_LIMIT_ENABLED=True)
            @server.post('/login')
            def login():
                self.calls.append(True)
                return 'Authentication attempted',200
            @server.get('/health')
            def health():return 'ok'
            limiter=install_login_throttling(server)
            self.apps.append(server.test_client());self.limiters.append(limiter)
        self.addCleanup(self.factory.stop)

    def attempt(self,i=0,user='someone',ip='192.0.2.10',**kwargs):
        return self.apps[i].post('/login',data={'username':user},environ_overrides={'REMOTE_ADDR':ip},**kwargs)

    def test_account_limit_shared_across_workers_addresses_and_case(self):
        for i in range(5):
            self.assertEqual(self.attempt(i%2,user=' Someone ' if i%2 else 'someone',ip='192.0.2.'+str(i+1)).status_code,200)
        response=self.attempt(1,ip='192.0.2.99')
        self.assertEqual(response.status_code,429)
        self.assertIn('Retry-After',response.headers)
        self.assertEqual(len(self.calls),5)
        keys=self.clients[0].keys('*')
        self.assertTrue(keys)
        self.assertTrue(all(b'someone' not in key for key in keys))
        self.assertEqual(self.apps[0].get('/health').status_code,200)

    def test_budget_recovers_after_the_moving_window(self):
        import time
        for _ in range(5):self.assertEqual(self.attempt().status_code,200)
        self.assertEqual(self.attempt().status_code,429)
        with patch('time.time',return_value=time.time()+61):
            self.assertEqual(self.attempt(1).status_code,200)

    def test_ip_budget_limits_username_spraying_and_ignores_spoofed_forwarding(self):
        for i in range(30):
            self.assertEqual(self.attempt(i%2,user='user'+str(i),headers={'X-Forwarded-For':'198.51.100.'+str(i)}).status_code,200)
        self.assertEqual(self.attempt(user='fresh-name',headers={'X-Forwarded-For':'203.0.113.1'}).status_code,429)
        self.assertEqual(len(self.calls),30)
        self.assertEqual(self.attempt(user='other-name',ip='192.0.2.11').status_code,200)

    def test_backend_outage_denies_login_with_sanitized_503_without_fallback(self):
        with patch.object(self.clients[0],'evalsha',side_effect=redis.ConnectionError('secret-backend-password')):
            response=self.attempt()
        self.assertEqual(response.status_code,503)
        self.assertNotIn(b'secret-backend-password',response.data)
        self.assertEqual(len(self.calls),0)
        self.assertEqual(self.apps[0].get('/health').status_code,200)

    def test_production_requires_authenticated_tls_backend_and_forbids_query_overrides(self):
        env=dict(APP_ENV='production',SECRET_KEY='test-only-key-long-enough-for-production-validation',
                 DATABASE_URL='mssql+pyodbc://u:p@example.invalid/db?Encrypt=yes&TrustServerCertificate=no')
        for uri in ('memory://','redis://:p@example.invalid','rediss://example.invalid','rediss://:p@example.invalid?ssl_cert_reqs=none'):
            with self.assertRaisesRegex(ValueError,'LOGIN_RATE_LIMIT_STORAGE_URI'):
                settings({**env,'LOGIN_RATE_LIMIT_STORAGE_URI':uri})
        config=settings({**env,'LOGIN_RATE_LIMIT_STORAGE_URI':'rediss://:p@example.invalid:6380/0'})
        self.assertTrue(config['LOGIN_RATE_LIMIT_ENABLED'])
