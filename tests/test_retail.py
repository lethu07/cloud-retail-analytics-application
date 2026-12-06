"""Local-only acceptance tests. No Azure credentials or original CSV writes."""
import csv
import hashlib
import io
import os
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.dialects import mssql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable
from src.retail_data import (SCHEMAS, ValidationError, eligible_date, identifier,
                             purchase_date, validate_datasets)
from src.retail_store import (RetailSchemaError, ensure_schema, fetch_household,
                              household_query, replace_datasets, retail_tables)

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / '.test-artifacts'
ARTIFACTS.mkdir(exist_ok=True)
# Multipart spooling and all explicit test files remain inside the workspace.
tempfile.tempdir = str(ARTIFACTS)
os.environ['DATABASE_URL'] = 'sqlite://'
os.environ['SECRET_KEY'] = 'local-tests-only-secret'
os.environ['RETAIL_ADMIN_USERS'] = 'admin'
from security_client import csrf_client, ensure_isolated
from src.app import app, db, User
ensure_isolated(app)


def csv_bytes(table, records, padded=False):
    out = io.StringIO(newline='')
    fields = SCHEMAS[table]
    writer = csv.writer(out)
    writer.writerow([f' {c} ' if padded else c for c in fields])
    for record in records:
        writer.writerow([record.get(c, '') for c in fields])
    return out.getvalue().encode()


def fixture_rows():
    households = [{'HSHD_NUM': ' 0010 ', 'L': ' Y ', **{c: ' null ' for c in SCHEMAS['households'][2:]}}]
    products = [{'PRODUCT_NUM': '00000002', 'DEPARTMENT': ' FOOD ', 'COMMODITY': 'DAIRY', 'BRAND_TY': 'PRIVATE', 'NATURAL_ORGANIC_FLAG': 'N'},
                {'PRODUCT_NUM': '00000010', 'DEPARTMENT': 'FOOD', 'COMMODITY': 'BAKERY', 'BRAND_TY': 'NATIONAL', 'NATURAL_ORGANIC_FLAG': 'Y'}]
    transaction = {'BASKET_NUM': '10', 'HSHD_NUM': '10', 'PURCHASE_': '25-AUG-19', 'PRODUCT_NUM': '2', 'SPEND': '-1.25', 'UNITS': '-1', 'STORE_R': ' EAST ', 'WEEK_NUM': '34', 'YEAR': '2019'}
    transactions = [transaction, {**transaction, 'BASKET_NUM': '2', 'PRODUCT_NUM': '10', 'SPEND': '3.50', 'UNITS': '2'},
                    {**transaction, 'BASKET_NUM': '2', 'PRODUCT_NUM': '2', 'SPEND': '0', 'UNITS': '0'}]
    return households, transactions, products


def validate_fixture(rows=None):
    h, t, p = rows or fixture_rows()
    return validate_datasets(io.BytesIO(csv_bytes('households', h, True)),
                             io.BytesIO(csv_bytes('transactions', t, True)),
                             io.BytesIO(csv_bytes('products', p, True)))


class ValidationTests(unittest.TestCase):
    def test_date_boundaries_every_day_multiple_years(self):
        for year in (2018, 2019, 2020, 2024):
            day = date(year, 1, 1)
            while day.year == year:
                expected = day.month in (8, 9, 10, 11, 12) and day.day >= {8:25, 9:24, 10:25, 11:24, 12:25}.get(day.month, 99)
                self.assertEqual(eligible_date(day), expected, str(day))
                day += timedelta(days=1)

    def test_normalization_signed_values_and_unknown_demographics(self):
        data = validate_fixture()
        self.assertEqual(data.households[0]['HSHD_NUM'], '0010')
        self.assertEqual(data.households[0]['L'], 'Y')
        self.assertTrue(all(data.households[0][c] is None for c in SCHEMAS['households'][2:]))
        self.assertEqual(data.products[0]['DEPARTMENT'], 'FOOD')
        self.assertEqual(data.transactions[0]['SPEND'], Decimal('-1.25'))
        self.assertEqual(data.transactions[0]['UNITS'], -1)
        self.assertEqual(data.transactions[0]['PURCHASE_'], date(2019, 8, 25))
        self.assertEqual(identifier(' 000010 ', 'HSHD_NUM'), '0010')

    def test_iso_and_original_dates_and_reject_ambiguous_invalid_dates(self):
        self.assertEqual(purchase_date('25-AUG-19'), purchase_date('2019-08-25'))
        for value in ('08/25/2019', '2019-02-30', '31-SEP-19', '2019-8-25', '2019-08-25T00:00:00'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                purchase_date(value)

    def test_schema_empty_encoding_and_malformed_csv(self):
        data = fixture_rows()
        for invalid in (b'', b'wrong\n1\n', b'\xff', b'HSHD_NUM,HSHD_NUM\n1,2\n', csv_bytes('transactions', [])):
            with self.subTest(value=invalid), self.assertRaises(ValidationError):
                validate_datasets(io.BytesIO(csv_bytes('households', data[0])), io.BytesIO(invalid), io.BytesIO(csv_bytes('products', data[2])))
        bad = csv_bytes('transactions', data[1]) + b'1,2\n'
        with self.assertRaises(ValidationError) as caught:
            validate_datasets(io.BytesIO(csv_bytes('households', data[0])), io.BytesIO(bad), io.BytesIO(csv_bytes('products', data[2])))
        self.assertEqual(caught.exception.counts.rejected, 1)

    def test_reject_duplicate_dimensions_after_id_normalization(self):
        for dimension in (0, 2):
            rows = fixture_rows()
            row = dict(rows[dimension][0])
            key = 'HSHD_NUM' if dimension == 0 else 'PRODUCT_NUM'
            row[key] = str(int(row[key]))
            rows[dimension].append(row)
            with self.subTest(dimension=dimension), self.assertRaises(ValidationError):
                validate_fixture(rows)

    def test_invalid_types_keys_dates_relationships(self):
        changes = [('HSHD_NUM','9999'), ('PRODUCT_NUM','9999'), ('BASKET_NUM','1.0'),
                   ('BASKET_NUM','9223372036854775808'), ('YEAR','2018'), ('YEAR','null'),
                   ('UNITS','1.5'), ('SPEND','NaN'), ('SPEND','1.234'), ('SPEND','1000000000000'),
                   ('PURCHASE_','2019-02-30'), ('WEEK_NUM','54'), ('STORE_R',' null ')]
        for field, value in changes:
            rows = fixture_rows(); rows[1][0][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValidationError) as caught:
                validate_fixture(rows)
            self.assertGreaterEqual(caught.exception.counts.rejected, 1)

    def test_basket_identity_and_line_key_validation(self):
        for field, value in (('PURCHASE_', '2019-08-26'), ('STORE_R', 'WEST')):
            rows = fixture_rows(); rows[1][2][field] = value
            with self.subTest(field=field), self.assertRaises(ValidationError):
                validate_fixture(rows)
        rows = fixture_rows(); rows[1].append(dict(rows[1][0]))
        with self.assertRaises(ValidationError):
            validate_fixture(rows)
        rows = fixture_rows(); rows[0].append({**rows[0][0], 'HSHD_NUM':'11'}); rows[1][2]['HSHD_NUM']='11'
        with self.assertRaises(ValidationError):
            validate_fixture(rows)

    def test_validate_outside_window_and_exact_counts(self):
        rows = fixture_rows()
        rows[1].append({**rows[1][0], 'BASKET_NUM':'100', 'PURCHASE_':'2019-08-24'})
        data = validate_fixture(rows)
        self.assertEqual((data.counts.original, data.counts.accepted, data.counts.excluded, data.counts.rejected), (4,3,1,0))
        rows[1][-1]['PRODUCT_NUM']='999'
        with self.assertRaises(ValidationError) as caught:
            validate_fixture(rows)
        self.assertEqual(caught.exception.counts.rejected, 1)
        self.assertEqual(caught.exception.counts.excluded, 0)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.data = validate_fixture()
        replace_datasets(self.engine, self.data)

    def tearDown(self):
        self.engine.dispose()

    def test_joins_numeric_six_column_sort_and_padded_search(self):
        for value in (10, '10', ' 0010 '):
            rows = fetch_household(self.engine, value)
            self.assertEqual(len(rows), 3)
            self.assertEqual([(int(r['BASKET_NUM']),int(r['PRODUCT_NUM'])) for r in rows], [(2,2),(2,10),(10,2)])
            self.assertEqual(rows[0]['COMMODITY'], 'DAIRY')
            self.assertIsInstance(rows[0]['DATE'], date)
            self.assertIsInstance(rows[0]['SPEND'], Decimal)
            keys = [(int(r['HSHD_NUM']),int(r['BASKET_NUM']),r['DATE'],int(r['PRODUCT_NUM']),r['DEPARTMENT'],r['COMMODITY']) for r in rows]
            self.assertEqual(keys, sorted(keys))
        sql = str(household_query(self.engine,10))
        order = sql.split('ORDER BY ')[1]
        self.assertEqual(order, 'CAST(transactions."HSHD_NUM" AS BIGINT), CAST(transactions."BASKET_NUM" AS BIGINT), transactions."PURCHASE_", CAST(transactions."PRODUCT_NUM" AS BIGINT), products."DEPARTMENT", products."COMMODITY"')

    def test_empty_search(self):
        self.assertEqual(fetch_household(self.engine, 999), [])

    def test_successful_replacement_and_user_preserved(self):
        with self.engine.begin() as c:
            c.execute(text('CREATE TABLE user (id INTEGER PRIMARY KEY, username TEXT)'))
            c.execute(text("INSERT INTO user VALUES (1, 'existing')"))
        rows = fixture_rows(); rows[1].pop()
        replace_datasets(self.engine, validate_fixture(rows))
        self.assertEqual(len(fetch_household(self.engine,10)), 2)
        with self.engine.connect() as c:
            self.assertEqual(c.execute(text('SELECT username FROM user')).scalar_one(), 'existing')

    def test_mid_replacement_failure_rolls_back_all_three_tables(self):
        original = [dict(row) for row in fetch_household(self.engine,10)]
        def fail(_conn,_cursor,statement,_parameters,_context,_many):
            if statement.startswith('INSERT INTO products'):
                raise RuntimeError('Password=NEVER_EXPOSE')
        event.listen(self.engine, 'before_cursor_execute', fail)
        try:
            rows=fixture_rows();rows[0][0]['L']='N'
            with self.assertRaises(RuntimeError):
                replace_datasets(self.engine, validate_fixture(rows))
        finally:
            event.remove(self.engine, 'before_cursor_execute', fail)
        self.assertEqual([dict(row) for row in fetch_household(self.engine,10)], original)

    def test_database_date_year_fk_and_primary_key_constraints(self):
        _,h,p,t=retail_tables(self.engine)
        base=dict(self.data.transactions[0]);base['BASKET_NUM']='00000999'
        for changes in ({'PURCHASE_':date(2019,8,24)}, {'YEAR':2018}, {'HSHD_NUM':'9999'}, {'PRODUCT_NUM':'99999999'}, {'WEEK_NUM':54}, {'BASKET_NUM':self.data.transactions[0]['BASKET_NUM']}):
            with self.subTest(changes=changes), self.assertRaises(IntegrityError):
                with self.engine.begin() as c:
                    c.execute(t.insert(),{**base,**changes})

    def test_refuse_legacy_tables_without_deleting_data(self):
        engine=create_engine('sqlite://')
        try:
            with engine.begin() as c:
                c.execute(text('CREATE TABLE households (HSHD_NUM TEXT)'))
                c.execute(text("INSERT INTO households VALUES ('0010')"))
            with self.assertRaises(RetailSchemaError):replace_datasets(engine,self.data)
            with engine.connect() as c:self.assertEqual(c.execute(text('SELECT COUNT(*) FROM households')).scalar_one(),1)
        finally:engine.dispose()

    def test_azure_sql_ddl_and_query_compile_without_connection(self):
        class Azure:
            dialect=mssql.dialect()
        metadata = retail_tables(Azure())[0]
        t = metadata.tables["dbo.transactions"]
        ddl=str(CreateTable(t).compile(dialect=mssql.dialect()))
        sql=str(household_query(Azure(),10).compile(dialect=mssql.dialect()))
        for expected in ('dbo.transactions','NUMERIC(14, 2)','DATE','ck_transactions_required_dates','FOREIGN KEY'):
            self.assertIn(expected,ddl)
        self.assertIn('DATEPART(month,',ddl)
        self.assertIn('dbo.households',sql)
        self.assertIn('AS BIGINT',sql)


class WebTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, RETAIL_ADMIN_USERS={'admin'})
        self.ctx=app.app_context();self.ctx.push()
        db.session.remove()
        retail_tables(db.engine)[0].drop_all(db.engine)
        db.drop_all();db.create_all()
        replace_datasets(db.engine,validate_fixture())
        self.client=csrf_client(app)
        self.client.post('/register',data={'username':'admin','email':'admin@example.com','password':'password123'})

    def tearDown(self):
        db.session.remove();self.ctx.pop()

    def form(self,rows=None):
        self.client.get('/upload')
        with self.client.session_transaction() as session:token=session['upload_csrf']
        h,t,p=rows or fixture_rows()
        return {'csrf_token':token,'households':(io.BytesIO(csv_bytes('households',h)),'h.csv'),
                'transactions':(io.BytesIO(csv_bytes('transactions',t)),'t.csv'),
                'products':(io.BytesIO(csv_bytes('products',p)),'p.csv')}

    def test_authentication_and_upload_authorization(self):
        self.client.post('/logout')
        self.assertEqual(self.client.get('/upload').status_code,302)
        self.client.post('/register',data={'username':'viewer','email':'viewer@example.com','password':'password123'})
        self.assertEqual(self.client.get('/upload').status_code,403)
        self.assertEqual(self.client.post('/upload',data={}).status_code,403)
        self.client.post('/logout')
        response=self.client.post('/login',data={'username':'admin','password':'password123'},follow_redirects=True)
        self.assertIn(b'Welcome, admin',response.data)
        self.assertNotIn('password123',User.query.filter_by(username='admin').first().password_hash)

    def test_csrf_and_missing_files(self):
        self.assertEqual(self.client.post('/upload',data={}).status_code,400)
        self.assertEqual(self.client.post('/upload',data={'csrf_token':'invalid-☃'}).status_code,400)
        form=self.form();del form['products']
        self.assertEqual(self.client.post('/upload',data=form).status_code,400)
        self.assertEqual(len(fetch_household(db.engine,10)),3)

    def test_invalid_upload_validated_before_replacement(self):
        rows=fixture_rows();rows[1][0]['YEAR']='2018'
        with patch('src.app.replace_datasets') as replace:
            response=self.client.post('/upload',data=self.form(rows))
            replace.assert_not_called()
        self.assertEqual(response.status_code,400)
        self.assertIn(b'YEAR disagrees',response.data)
        self.assertIn(b'rejected 1',response.data)
        self.assertEqual(len(fetch_household(db.engine,10)),3)

    def test_successful_upload_counts_then_search_and_auth_preserved(self):
        rows=fixture_rows();rows[1].pop();rows[1].append({**rows[1][0],'BASKET_NUM':'100','PURCHASE_':'2019-08-24'})
        response=self.client.post('/upload',data=self.form(rows),follow_redirects=True)
        self.assertEqual(response.status_code,200)
        for value in (b'successfully replaced',b'original 3',b'accepted 2',b'excluded by date window 1',b'rejected 0'):
            self.assertIn(value,response.data)
        response=self.client.get('/search_hshd?hshd_num=0010')
        self.assertIn(b'Showing 2 row(s)',response.data)
        self.assertIn(b'Welcome, admin',self.client.get('/').data)
        self.assertEqual(User.query.count(),1)

    def test_search_empty_invalid_and_database_errors_are_distinct(self):
        response=self.client.get('/search_hshd?hshd_num=999')
        self.assertEqual(response.status_code,200);self.assertIn(b'No matching records',response.data)
        self.assertIn(b'valid numeric',self.client.get('/search_hshd?hshd_num=abc').data)
        with patch('src.app.fetch_household_rows',side_effect=RuntimeError('Password=NEVER_EXPOSE')):
            for url in ('/search_hshd?hshd_num=10','/hshd10'):
                response=self.client.get(url)
                self.assertEqual(response.status_code,503)
                self.assertNotIn(b'No matching records',response.data)
                self.assertNotIn(b'No rows found',response.data)
                self.assertNotIn(b'NEVER_EXPOSE',response.data)
        self.assertEqual(self.client.get('/hshd10').status_code,200)
        self.assertIn(b'Unknown',self.client.get('/hshd10').data)

    @unittest.skipIf(os.environ.get("RETAIL_SKIP_ORIGINAL_DATA_TESTS") == "1", "Original CSV upload acceptance is required locally; original data is excluded from CI.")
    def test_original_csv_web_upload_and_subsequent_search(self):
        self.client.get('/upload')
        with self.client.session_transaction() as session:token=session['upload_csrf']
        paths={name:ROOT/'The_Complete_Retail_Journey_Sample'/f'400_{name}.csv' for name in ('households','transactions','products')}
        before={name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in paths.items()}
        with ExitStack() as stack:
            form={name:(stack.enter_context(path.open('rb')),path.name) for name,path in paths.items()}
            form['csrf_token']=token
            response=self.client.post('/upload',data=form,follow_redirects=True)
        self.assertEqual(response.status_code,200)
        for value in (b'original 922,008',b'accepted 84,609',b'excluded by date window 837,399',b'rejected 0'):
            self.assertIn(value,response.data)
        self.assertIn(b'Showing 137 row(s)',self.client.get('/search_hshd?hshd_num=10').data)
        self.assertEqual(self.client.get('/hshd10').status_code,200)
        self.assertEqual(User.query.count(),1)
        _,h,p,t=retail_tables(db.engine)
        with db.engine.connect() as c:
            self.assertEqual(c.scalar(select(func.count()).select_from(h)),400)
            self.assertEqual(c.scalar(select(func.count()).select_from(p)),67284)
            self.assertEqual(c.scalar(select(func.count()).select_from(t)),84609)
            self.assertEqual(c.scalar(select(func.sum(t.c.SPEND))),Decimal('318336.86'))
        self.assertEqual({name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in paths.items()},before)
        print('Original CSV web replacement and subsequent household search passed.',flush=True)

    def test_failed_upload_rollback_and_safe_error(self):
        def fail(_conn,_cursor,statement,_parameters,_context,_many):
            if statement.startswith('INSERT INTO products'):raise RuntimeError('Password=NEVER_EXPOSE')
        form=self.form()
        event.listen(db.engine,'before_cursor_execute',fail)
        try:response=self.client.post('/upload',data=form)
        finally:event.remove(db.engine,'before_cursor_execute',fail)
        self.assertEqual(response.status_code,503)
        self.assertIn(b'No retail changes were committed',response.data)
        self.assertNotIn(b'NEVER_EXPOSE',response.data)
        self.assertEqual(len(fetch_household(db.engine,10)),3)
        self.assertEqual(User.query.count(),1)


@unittest.skipIf(os.environ.get("RETAIL_SKIP_ORIGINAL_DATA_TESTS") == "1", "Original assignment CSVs are unavailable in public CI; full local acceptance is required.")
class OriginalDatasetAcceptanceTests(unittest.TestCase):
    def test_original_csv_pipeline_database_metrics_and_household10(self):
        paths={name:ROOT/'The_Complete_Retail_Journey_Sample'/f'400_{name}.csv' for name in ('households','transactions','products')}
        self.assertTrue(all(p.exists() for p in paths.values()), 'Original CSVs are required for full acceptance testing')
        def hashes():
            result={}
            for name,path in paths.items():
                digest=hashlib.sha256()
                with path.open('rb') as f:
                    for chunk in iter(lambda:f.read(1024*1024),b''):digest.update(chunk)
                result[name]=digest.hexdigest()
            return result
        before=hashes()
        data=validate_datasets(paths['households'],paths['transactions'],paths['products'])
        self.assertEqual((data.counts.original,data.counts.accepted,data.counts.excluded,data.counts.rejected),(922008,84609,837399,0))
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as folder:
            engine=create_engine('sqlite:///'+str(Path(folder)/'acceptance.db'))
            try:
                command=[sys.executable,'-B','-c',"import sys,runpy; sys.path.insert(0,'tests'); import security_client; sys.argv[0]='src/upload_initial_data.py'; runpy.run_module('src.upload_initial_data',run_name='__main__')",'--data-dir',str(paths['households'].parent),'--database-url','sqlite:///'+str(Path(folder)/'acceptance.db')]
                result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,check=True)
                for expected_count in ('original 922,008','accepted 84,609','excluded by date window 837,399','rejected 0'):
                    self.assertIn(expected_count,result.stdout)
                print('Initial loader CLI:',result.stdout.strip(),flush=True)
                _,h,p,t=retail_tables(engine)
                with engine.connect() as c:
                    metrics={
                        'households':c.scalar(select(func.count()).select_from(h)),
                        'products':c.scalar(select(func.count()).select_from(p)),
                        'transactions':c.scalar(select(func.count()).select_from(t)),
                        'active_households':c.scalar(select(func.count(func.distinct(t.c.HSHD_NUM)))),
                        'active_products':c.scalar(select(func.count(func.distinct(t.c.PRODUCT_NUM)))),
                        'baskets':c.scalar(select(func.count(func.distinct(t.c.BASKET_NUM)))),
                        'sales':c.scalar(select(func.sum(t.c.SPEND))),
                        'units':c.scalar(select(func.sum(t.c.UNITS))),
                        'dates':c.scalar(select(func.count(func.distinct(t.c.PURCHASE_)))),
                        'unmatched_households':c.scalar(select(func.count()).select_from(t.outerjoin(h)).where(h.c.HSHD_NUM.is_(None))),
                        'unmatched_products':c.scalar(select(func.count()).select_from(t.outerjoin(p)).where(p.c.PRODUCT_NUM.is_(None))),
                    }
                expected={'households':400,'products':67284,'transactions':84609,'active_households':347,'active_products':24927,'baskets':8238,'sales':Decimal('318336.86'),'units':108513,'dates':68,'unmatched_households':0,'unmatched_products':0}
                self.assertEqual(metrics,expected)
                rows=fetch_household(engine,' 0010 ')
                h10={'rows':len(rows),'2018':sum(r['DATE'].year==2018 for r in rows),'2019':sum(r['DATE'].year==2019 for r in rows),'baskets':len({r['BASKET_NUM'] for r in rows}),'sales':sum((r['SPEND'] for r in rows),Decimal(0))}
                self.assertEqual(h10,{'rows':137,'2018':61,'2019':76,'baskets':16,'sales':Decimal('738.13')})
                sortkeys=[(int(r['HSHD_NUM']),int(r['BASKET_NUM']),r['DATE'],int(r['PRODUCT_NUM']),r['DEPARTMENT'],r['COMMODITY']) for r in rows]
                self.assertEqual(sortkeys,sorted(sortkeys))
                print('\nORIGINAL DATA ACCEPTANCE:',metrics,'COUNTS:',data.counts,'HOUSEHOLD 10:',h10,flush=True)
            finally:engine.dispose()
        self.assertEqual(hashes(),before,'Original CSV bytes must remain unchanged')
        print('Original CSV SHA-256 hashes unchanged:',before,flush=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
