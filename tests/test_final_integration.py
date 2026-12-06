"""Deployment guards, form security, source packaging and integrated data replacement."""
import io
from decimal import Decimal
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote_plus
import zipfile

from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.security import check_password_hash
from security_client import csrf_client, ensure_isolated
from src.configuration import odbc_options, settings
from src.app import app, db, User
ensure_isolated(app)
from src.retail_data import validate_datasets
from src.retail_store import replace_datasets, retail_tables
from src.analytics import build_dashboard
from src.basket_analysis import build_basket_analysis
from src.churn_analysis import build_churn_analysis
from src.demand_forecasting import build_forecasting
from test_forecasting import calendar_fixture, fixture_rows, serialized
from scripts.package_source import build_archive

ROOT=Path(__file__).resolve().parents[1]
ARTIFACTS=ROOT/'.test-artifacts';ARTIFACTS.mkdir(exist_ok=True)


class ProductionSettingsTests(unittest.TestCase):
    def good(self):
        return dict(LOGIN_RATE_LIMIT_STORAGE_URI='rediss://:placeholder@redis.example.invalid:6380/0',APP_ENV='production',SECRET_KEY='unit-test-only-key-which-is-at-least-32-characters',
                    DATABASE_URL='mssql+pyodbc://user:placeholder@database.example.invalid/test?driver=ODBC+Driver+18+for+SQL+Server&Encrypt=yes&TrustServerCertificate=no')

    def test_fail_closed_missing_secret_database_or_encryption(self):
        for changes in ({'SECRET_KEY':''},{'SECRET_KEY':' '*40},{'DATABASE_URL':''},{'DATABASE_URL':'sqlite:///users.db'},
                        {'DATABASE_URL':'mssql+pyodbc://user:SECRET_MUST_NOT_LEAK@host/db?Encrypt=no&TrustServerCertificate=yes'}):
            with self.subTest(changes=list(changes)),self.assertRaises(ValueError) as caught:settings({**self.good(),**changes})
            self.assertNotIn('SECRET_MUST_NOT_LEAK',str(caught.exception))

    def test_secure_cookies_stable_secret_and_azure_detection(self):
        config=settings(self.good())
        self.assertTrue(config['PRODUCTION']);self.assertTrue(config['SESSION_COOKIE_SECURE']);self.assertTrue(config['SESSION_COOKIE_HTTPONLY'])
        self.assertEqual(config['SESSION_COOKIE_SAMESITE'],'Lax');self.assertEqual(config['SECRET_KEY'],self.good()['SECRET_KEY'])
        self.assertFalse(settings({})['PRODUCTION'])
        with self.assertRaises(ValueError):settings({'WEBSITE_SITE_NAME':'test-site'})

    def test_odbc_connect_form_and_braced_semicolon_passwords(self):
        odbc='Driver={ODBC Driver 18 for SQL Server};Server=example.invalid;Database=test;UID=user;PWD={contains;Encrypt=no};Encrypt=yes;TrustServerCertificate=no;'
        url='mssql+pyodbc:///?odbc_connect='+quote_plus(odbc)
        self.assertEqual(settings({**self.good(),'DATABASE_URL':url})['SQLALCHEMY_DATABASE_URI'],url)
        self.assertEqual(odbc_options(odbc)['encrypt'],'yes')
        with self.assertRaises(ValueError):odbc_options('Encrypt=no;Encrypt=yes;TrustServerCertificate=no')

    def test_standalone_test_import_cannot_use_an_inherited_file_database(self):
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as folder:
            sentinel=Path(folder)/'must-not-touch.db'
            with sqlite3.connect(sentinel) as c:c.execute('CREATE TABLE sentinel (value INTEGER)');c.execute('INSERT INTO sentinel VALUES (123)')
            environment={**os.environ,'DATABASE_URL':'sqlite:///'+str(sentinel),'APP_ENV':'production'}
            code="import sys; sys.path.insert(0,'tests'); import test_final_integration as t; assert t.app.config['SQLALCHEMY_DATABASE_URI']=='sqlite://'; context=t.app.app_context(); context.push(); t.db.drop_all(); t.db.create_all(); context.pop()"
            result=subprocess.run([sys.executable,'-B','-c',code],cwd=ROOT,env=environment,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,'Standalone test import must force an isolated in-memory database before app import.')
            with sqlite3.connect(sentinel) as c:self.assertEqual(c.execute('SELECT value FROM sentinel').fetchone()[0],123)

    def test_current_rubric_section_including_selection_is_within_200_words(self):
        text=(ROOT/'README.md').read_text().split('### Requirement 1:')[1].split('### Requirement 2:')[0]
        self.assertLessEqual(len(re.findall(r"\b[\w’-]+\b",text)),200)
        for term in ('Linear Regression','Random Forest','Gradient Boosting','profitability'):self.assertIn(term,text)


class SecurityWebTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True,PRODUCTION=False,RETAIL_ADMIN_USERS={'admin'},SESSION_COOKIE_SECURE=False)
        self.ctx=app.app_context();self.ctx.push();db.session.remove()
        retail_tables(db.engine)[0].drop_all(db.engine);db.drop_all();db.create_all()
        self.raw=app.test_client();self.client=csrf_client(app)

    def tearDown(self):db.session.remove();self.ctx.pop()

    def token(self,client=None):
        client=client or self.raw;client.get('/')
        with client.session_transaction() as session:return session['csrf_token']

    def test_all_state_changing_public_forms_reject_missing_wrong_tokens(self):
        for path in ('/register','/login','/logout','/search_hshd'):
            self.assertEqual(self.raw.post(path,data={}).status_code,400)
            self.assertEqual(self.raw.post(path,data={'csrf_token':'wrong'}).status_code,400)
        self.assertEqual(User.query.count(),0)

    def test_registration_validation_hashing_and_token_rotation(self):
        token=self.token()
        response=self.raw.post('/register',data={'username':'viewer','email':'viewer@example.com','password':'password123','csrf_token':token})
        self.assertEqual(response.status_code,302)
        user=User.query.first();self.assertTrue(check_password_hash(user.password_hash,'password123'))
        new=self.token();self.assertNotEqual(token,new)
        self.assertEqual(self.raw.post('/logout',data={'csrf_token':token}).status_code,400)
        self.assertEqual(self.raw.post('/logout',data={'csrf_token':new}).status_code,302)
        for data in ({},{'username':'x'*81,'email':'a@example.com','password':'password123'},
                     {'username':'x','email':'invalid','password':'password123'},{'username':'x','email':'a@example.com','password':'x'*257}):
            self.assertEqual(self.client.post('/register',data=data).status_code,302)
        self.assertEqual(User.query.count(),1)

    def test_reserved_production_admin_signup_and_explicit_bootstrap(self):
        with patch.dict(app.config,PRODUCTION=True):
            response=self.client.post('/register',data={'username':'ADMIN','email':'someone@example.com','password':'password123'},follow_redirects=True)
            self.assertIn(b'reserved',response.data);self.assertEqual(User.query.count(),0)
        result=app.test_cli_runner().invoke(args=['create-admin','--username','admin','--email','admin@example.com'],input='password123\npassword123\n')
        self.assertEqual(result.exit_code,0,result.output);self.assertNotIn('password123',result.output)
        self.assertTrue(check_password_hash(User.query.first().password_hash,'password123'))
        result=app.test_cli_runner().invoke(args=['init-schema'])
        self.assertEqual(result.exit_code,0,result.output);self.assertEqual(User.query.count(),1)

    def test_https_cookie_security_headers_and_safe_db_errors(self):
        with patch.dict(app.config,PRODUCTION=True,SESSION_COOKIE_SECURE=True):
            response=self.raw.get('/',base_url='https://localhost')
            cookie=response.headers['Set-Cookie']
            for flag in ('Secure','HttpOnly','SameSite=Lax'):self.assertIn(flag,cookie)
            self.assertIn('max-age',response.headers['Strict-Transport-Security'])
        self.assertEqual(response.headers['Cache-Control'],'private, no-store')
        self.assertEqual(response.headers['X-Frame-Options'],'DENY')
        with self.raw.session_transaction() as s:s['user_id']=1
        with patch('src.app.db.session.get',side_effect=OperationalError('secret SQL',{},Exception('Password=NEVER_EXPOSE'))):
            response=self.raw.get('/')
        self.assertEqual(response.status_code,503);self.assertNotIn(b'NEVER_EXPOSE',response.data)

    def test_duplicate_registration_commit_error_is_rolled_back_safely(self):
        with patch('src.app.db.session.commit',side_effect=IntegrityError('secret SQL',{},Exception('NEVER_EXPOSE'))):
            response=self.client.post('/register',data={'username':'race','email':'race@example.com','password':'password123'},follow_redirects=True)
        self.assertIn(b'already registered',response.data);self.assertNotIn(b'NEVER_EXPOSE',response.data)
        self.assertEqual(User.query.count(),0)

    def test_cold_holiday_cache_failure_does_not_break_other_pages(self):
        self.client.post('/register',data={'username':'viewer','email':'viewer@example.com','password':'password123'})
        h,t,p=fixture_rows()
        replace_datasets(db.engine,validate_datasets(io.BytesIO(serialized('households',h)),io.BytesIO(serialized('transactions',t)),io.BytesIO(serialized('products',p))))
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as cache,patch('src.holiday_calendar.CACHE_DIR',Path(cache)),patch('src.holiday_calendar.download',side_effect=OSError('Source unavailable')):
            for path in ('/','/hshd10','/search_hshd?hshd_num=10','/dashboard','/basket-analysis','/customer-churn','/demand-forecasting'):
                self.assertEqual(self.client.get(path).status_code,200,path)
            model=build_forecasting(db.engine,{})
            self.assertFalse(model['calendar']['available'])
            self.assertEqual([m['key'] for m in model['model']['models']],['mean','calendar'])

    def test_admin_authorization_and_upload_limit_remain_enforced(self):
        self.client.post('/register',data={'username':'viewer','email':'viewer@example.com','password':'password123'})
        self.assertEqual(self.client.get('/upload').status_code,403)
        with patch.dict(app.config,MAX_CONTENT_LENGTH=100):
            self.assertEqual(self.raw.post('/register',data={'username':'x'*500}).status_code,413)


class PackagingTests(unittest.TestCase):
    def test_runtime_and_submission_exclude_sensitive_and_generated_files(self):
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as folder:
            root=Path(folder)
            for name in ('src/app.py','src/templates/index.html','requirements.txt','startup.sh','tests/test_example.py','docs/README.md',
                         '.env','.DS_Store','src/.env','src/private.key','src/local.db','src/data.csv','src/__pycache__/x.py',
                         '.cache/US-2018.json','The_Complete_Retail_Journey_Sample/400_transactions.csv'):
                path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('fixture')
            (root/'src/link.py').symlink_to(ROOT/'README.md')
            runtime=build_archive(root/'out.zip',root=root)
            self.assertEqual(set(runtime),{'src/app.py','src/templates/index.html','requirements.txt','startup.sh'})
            submission=build_archive(root/'submission.zip',submission=True,root=root)
            self.assertIn('tests/test_example.py',submission)
            for name in submission:
                self.assertNotIn('.env',name);self.assertNotIn('.db',name);self.assertNotIn('__pycache__',name)
            with zipfile.ZipFile(root/'out.zip') as archive:self.assertEqual(set(archive.namelist()),set(runtime))
            with self.assertRaises(ValueError):build_archive(root.parent/'outside.zip',root=root)


@unittest.skipIf(os.environ.get('RETAIL_SKIP_ORIGINAL_DATA_TESTS')=='1','Full original CSV acceptance is required locally; original data is excluded from public CI.')
class FullApplicationReplacementTests(unittest.TestCase):
    def test_original_baseline_and_one_upload_refreshes_every_analysis(self):
        app.config.update(TESTING=True,PRODUCTION=False,RETAIL_ADMIN_USERS={'admin'},SESSION_COOKIE_SECURE=False)
        source=ROOT/'The_Complete_Retail_Journey_Sample'
        data=validate_datasets(source/'400_households.csv',source/'400_transactions.csv',source/'400_products.csv')
        with app.app_context(),patch('src.demand_forecasting.load_calendar',side_effect=calendar_fixture):
            db.session.remove();retail_tables(db.engine)[0].drop_all(db.engine);db.drop_all();db.create_all();replace_datasets(db.engine,data)
            client=csrf_client(app);client.post('/register',data={'username':'admin','email':'admin@example.com','password':'password123'})
            d=build_dashboard(db.engine,{})
            self.assertEqual((d['kpis']['records'],d['kpis']['spending'],d['kpis']['units']),(84609,Decimal('318336.86'),108513))
            from src.retail_store import fetch_household
            self.assertEqual(len(fetch_household(db.engine,10)),137)
            self.assertEqual(build_basket_analysis(db.engine,{})['kpis']['baskets'],8201)
            self.assertEqual(build_churn_analysis(db.engine,{})['kpis']['high'],7)
            self.assertAlmostEqual(build_forecasting(db.engine,{})['model']['models'][-1]['mae'],329.3506236880631,places=5)
            # A different, complete validated set exercises replacement without touching originals.
            h,t,p=fixture_rows()
            p.append({**p[0],'PRODUCT_NUM':'3','COMMODITY':'CHEESE'})
            extra=[{**r,'PRODUCT_NUM':'3','SPEND':'1.00','UNITS':'1'} for r in t if r['STORE_R']=='EAST' and r['PURCHASE_']!='2018-08-24']
            t.extend(extra)
            client.get('/upload')
            with client.session_transaction() as s:token=s['upload_csrf']
            form={'csrf_token':token,'households':(io.BytesIO(serialized('households',h)),'h.csv'),'transactions':(io.BytesIO(serialized('transactions',t)),'t.csv'),'products':(io.BytesIO(serialized('products',p)),'p.csv')}
            self.assertEqual(client.post('/upload',data=form).status_code,302)
            self.assertEqual(len(fetch_household(db.engine,10)),138)
            self.assertEqual(build_dashboard(db.engine,{})['kpis']['records'],138)
            b=build_basket_analysis(db.engine,{'min_count':'1','min_support':'0','min_confidence':'0','min_lift':'0'})
            self.assertEqual((b['kpis']['baskets'],b['kpis']['multi_item'],b['kpis']['rules']),(68,68,2))
            self.assertEqual(build_churn_analysis(db.engine,{})['kpis']['households'],1)
            self.assertEqual(build_forecasting(db.engine,{})['count'],68)
            for path in ('/','/hshd10','/search_hshd?hshd_num=10','/upload','/dashboard','/basket-analysis','/customer-churn','/demand-forecasting'):
                self.assertEqual(client.get(path).status_code,200,path)
            self.assertEqual(User.query.count(),1)
            print('\nFINAL INTEGRATION: original baselines verified; one atomic CSV replacement refreshed search, dashboard, baskets, risk and forecasting; authentication retained.',flush=True)
            db.session.remove()


if __name__=='__main__':unittest.main(verbosity=2)
