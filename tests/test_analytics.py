"""Dashboard tests: isolated local databases only; no cloud connections."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.dialects import mssql
from werkzeug.datastructures import MultiDict
from src.analytics import FilterError, build_dashboard, dashboard_query
from src.retail_data import SCHEMAS, validate_datasets
from src.retail_store import replace_datasets, retail_tables

ROOT=Path(__file__).resolve().parents[1]
ARTIFACTS=ROOT/'.test-artifacts'
ARTIFACTS.mkdir(exist_ok=True)
tempfile.tempdir=str(ARTIFACTS)
os.environ['DATABASE_URL']='sqlite://'
os.environ['SECRET_KEY']='local-tests-only-secret'
os.environ['RETAIL_ADMIN_USERS']='admin'
from security_client import csrf_client, ensure_isolated
from src.app import app, db
ensure_isolated(app)


def fixture_rows():
    households=[{'HSHD_NUM':str(h),'L':loyalty, **{c:'null' for c in SCHEMAS['households'][2:]},'INCOME_RANGE':income}
                for h,loyalty,income in ((10,'Y','null'),(11,'N','UNDER 35K'),(12,'Y','150K+'))]
    products=[{'PRODUCT_NUM':str(p),'DEPARTMENT':department,'COMMODITY':commodity,'BRAND_TY':brand,'NATURAL_ORGANIC_FLAG':'N'}
              for p,department,commodity,brand in ((2,'FOOD','DAIRY','PRIVATE'),(10,'FOOD','BAKERY','NATIONAL'),(20,'NON-FOOD','PET','PRIVATE'))]
    records=[(1,10,'2018-08-25',2,'10.00',2,'EAST'),(1,10,'2018-08-25',10,'-2.00',-1,'EAST'),
             (2,10,'2018-09-24',2,'0.00',0,'EAST'),(3,11,'2019-08-25',2,'20.00',4,'WEST'),
             (3,11,'2019-08-25',20,'5.00',1,'WEST'),(4,12,'2019-11-24',10,'7.50',1,'CENTRAL'),
             (5,11,'2019-12-25',10,'-1.00',-1,'WEST'),(900,10,'2019-08-24',2,'999.00',100,'EAST')]
    transactions=[dict(zip(SCHEMAS['transactions'],(str(b),str(h),day,str(p),spend,str(units),region,'34',day[:4])))
                  for b,h,day,p,spend,units,region in records]
    return households,transactions,products


def serialized(table,rows):
    out=io.StringIO(newline='');writer=csv.DictWriter(out,fieldnames=SCHEMAS[table]);writer.writeheader();writer.writerows(rows)
    return out.getvalue().encode()


def validated(rows=None):
    h,t,p=rows or fixture_rows()
    return validate_datasets(io.BytesIO(serialized('households',h)),io.BytesIO(serialized('transactions',t)),io.BytesIO(serialized('products',p)))


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        replace_datasets(self.engine,validated())

    def tearDown(self):
        self.engine.dispose()

    def test_kpis_are_signed_distinct_and_decimal(self):
        d=build_dashboard(self.engine,{})
        self.assertEqual(d['kpis'],dict(records=7,spending=Decimal('39.50'),baskets=5,households=3,basket_value=Decimal('7.90'),units=6,products=3,frequency=Decimal('1.67'),spending_per_household=Decimal('13.17'),observed_dates=5))
        self.assertEqual(d['negative_spend_records'],2)
        self.assertEqual(d['options']['year'],['2018','2019'])
        self.assertEqual(len(d['charts']),8)

    def test_each_filter_and_all_filters_together(self):
        cases=[({'year':'2018'},3,'8.00',2),({'month':'8'},4,'33.00',2),
               ({'region':'WEST'},3,'24.00',2),({'department':'FOOD'},6,'34.50',5),
               ({'commodity':'DAIRY'},3,'30.00',3),({'loyalty':'N'},3,'24.00',2),
               ({'year':'2019','month':'8','region':'WEST','department':'FOOD','commodity':'DAIRY','loyalty':'N'},1,'20.00',1)]
        for filters,records,spending,baskets in cases:
            with self.subTest(filters=filters):
                d=build_dashboard(self.engine,filters)
                self.assertEqual((d['kpis']['records'],d['kpis']['spending'],d['kpis']['baskets']),(records,Decimal(spending),baskets))
                for groups in d['groups'].values():
                    self.assertEqual(sum((g['spending'] for g in groups),Decimal(0)),Decimal(spending))

    def test_unknown_income_frequency_and_shared_basket_semantics(self):
        d=build_dashboard(self.engine,{})
        income={g['label']:g for g in d['groups']['income']}
        self.assertEqual(income['Unknown']['spending'],Decimal('8.00'))
        self.assertEqual(d['unknown_income_households'],1)
        loyalty={g['label']:g for g in d['groups']['loyalty']}
        self.assertEqual(loyalty['Y']['frequency'],Decimal('1.50'))
        self.assertEqual(loyalty['N']['frequency'],Decimal('2.00'))
        department={g['label']:g for g in d['groups']['department']}
        self.assertEqual(department['FOOD']['baskets'],5)
        self.assertEqual(department['NON-FOOD']['baskets'],1)
        self.assertIn('do not establish program impact',' '.join(i['recommendation'] for i in d['insights']))

    def test_no_matches_has_no_division_errors_or_fabricated_charts(self):
        d=build_dashboard(self.engine,{'year':'2018','region':'CENTRAL'})
        self.assertEqual(d['kpis']['records'],0)
        self.assertEqual(d['kpis']['spending'],Decimal(0))
        self.assertIsNone(d['kpis']['basket_value'])
        self.assertEqual(d['charts'],[])
        self.assertEqual(d['insights'][0]['title'],'No matching observations')

    def test_invalid_or_duplicate_filter_values(self):
        for args in ({'year':'2020'},{'month':'1'},{'year':"2019 OR 1=1"},{'region':'missing'},MultiDict([('year','2018'),('year','2019')])):
            with self.subTest(args=args),self.assertRaises(FilterError):build_dashboard(self.engine,args)

    def test_required_date_predicate_defends_against_legacy_bad_rows(self):
        _,_,_,t=retail_tables(self.engine)
        bad={**validated().transactions[0],'BASKET_NUM':'00000900','PURCHASE_':date(2019,8,24),'YEAR':2019,'SPEND':Decimal('999.00')}
        with self.engine.begin() as c:
            c.execute(text('PRAGMA ignore_check_constraints=ON'))
            c.execute(t.insert(),bad)
            c.execute(text('PRAGMA ignore_check_constraints=OFF'))
        self.assertEqual(build_dashboard(self.engine,{})['kpis']['spending'],Decimal('39.50'))

    def test_missing_windows_are_not_filled_with_zero(self):
        d=build_dashboard(self.engine,{})
        monthly=d['charts'][0]['figure']['data']
        trace2018=next(t for t in monthly if t['name']=='2018')
        self.assertEqual(trace2018['x'],['Aug 25–31','Sep 24–30','Nov 24–30','Dec 25–31'])
        self.assertEqual(trace2018['y'],[8.0,0.0,None,None])
        # A measured zero (September) differs from absent observations (November).

    def test_top_ten_ranking_and_chart_group_totals(self):
        d=build_dashboard(self.engine,{})
        top=next(c for c in d['charts'] if c['id']=='commodities')
        self.assertEqual([r['label'] for r in top['rows']],['DAIRY','PET','BAKERY'])
        self.assertLessEqual(len(top['rows']),10)
        for groups in d['groups'].values():
            self.assertEqual(sum((g['spending'] for g in groups),Decimal(0)),d['kpis']['spending'])
        for chart in d['charts']:
            self.assertTrue(chart['figure']['data'])
            self.assertEqual(chart['figure']['layout']['autosize'],True)

    def test_next_request_sees_replacement_and_insights_change(self):
        before=build_dashboard(self.engine,{})
        rows=list(fixture_rows());rows[1]=[rows[1][4]]
        replace_datasets(self.engine,validated(rows))
        after=build_dashboard(self.engine,{})
        self.assertEqual(after['kpis']['spending'],Decimal('5.00'))
        self.assertEqual(after['options']['department'],['NON-FOOD'])
        self.assertNotEqual(before['insights'],after['insights'])
        self.assertIn('NON-FOOD',after['insights'][0]['finding'])

    def test_empty_database(self):
        _,h,p,t=retail_tables(self.engine)
        with self.engine.begin() as c:
            for table in (t,p,h):c.execute(table.delete())
        d=build_dashboard(self.engine,{})
        self.assertEqual(d['kpis']['records'],0)
        self.assertEqual(d['options']['year'],[])

    def test_sql_server_query_compilation_only(self):
        class Azure:
            dialect=mssql.dialect()
        sql=str(dashboard_query(Azure()).compile(dialect=mssql.dialect()))
        self.assertIn('dbo.transactions',sql)
        self.assertIn('dbo.households',sql)
        self.assertIn('DATEPART(month,',sql)
        self.assertIn('DATEPART(day,',sql)


class DashboardWebTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True,RETAIL_ADMIN_USERS={'viewer'})
        self.ctx=app.app_context();self.ctx.push()
        db.session.remove();retail_tables(db.engine)[0].drop_all(db.engine);db.drop_all();db.create_all()
        replace_datasets(db.engine,validated())
        self.client=csrf_client(app)
        self.client.post('/register',data={'username':'viewer','email':'viewer@example.com','password':'password123'})

    def tearDown(self):
        db.session.remove();self.ctx.pop()

    def test_authenticated_page_navigation_kpis_and_all_eight_charts(self):
        response=self.client.get('/dashboard')
        self.assertEqual(response.status_code,200)
        body=response.get_data(as_text=True)
        self.assertEqual(body.count('class="kpi-card"'),6)
        self.assertIn('39.50',body)
        self.assertIn('7.90',body)
        self.assertIn('sampled observation windows',body)
        self.assertNotIn('cdn.plot.ly',body)
        self.assertNotIn('$',body)
        self.assertEqual(response.headers['Cache-Control'],'private, no-store')
        figures=json.loads(re.search(r'<script id="dashboard-chart-data" type="application/json">(.*?)</script>',body,re.S).group(1))
        self.assertEqual(len(figures),8)
        self.assertIn('Analytics Dashboard',self.client.get('/').get_data(as_text=True))
        self.assertIn(b'function',self.client.get('/dashboard/plotly.js').data)

    def test_auth_required_for_dashboard_and_plotly_bundle(self):
        self.client.post('/logout')
        self.assertEqual(self.client.get('/dashboard').status_code,302)
        self.assertEqual(self.client.get('/dashboard/plotly.js').status_code,401)

    def test_non_admin_can_view_dashboard(self):
        app.config['RETAIL_ADMIN_USERS']=set()
        self.assertEqual(self.client.get('/dashboard').status_code,200)
        self.assertEqual(self.client.get('/upload').status_code,403)

    def test_invalid_filter_empty_results_and_safe_database_error(self):
        response=self.client.get('/dashboard?year=2020')
        self.assertEqual(response.status_code,400)
        self.assertIn(b'Reset filters',response.data)
        response=self.client.get('/dashboard?year=2018&region=CENTRAL')
        self.assertEqual(response.status_code,200)
        self.assertIn(b'No matching observations',response.data)
        with patch('src.app.build_dashboard',side_effect=RuntimeError('Password=NEVER_EXPOSE')):
            response=self.client.get('/dashboard')
        self.assertEqual(response.status_code,503)
        self.assertNotIn(b'NEVER_EXPOSE',response.data)
        self.assertIn(b'could not be loaded',response.data)

    def test_csv_upload_is_reflected_on_next_dashboard_request(self):
        self.client.get('/upload')
        with self.client.session_transaction() as s:token=s['upload_csrf']
        h,t,p=fixture_rows();t=[t[4]]
        form={'csrf_token':token,'households':(io.BytesIO(serialized('households',h)),'h.csv'),
              'transactions':(io.BytesIO(serialized('transactions',t)),'t.csv'),
              'products':(io.BytesIO(serialized('products',p)),'p.csv')}
        self.assertEqual(self.client.post('/upload',data=form).status_code,302)
        response=self.client.get('/dashboard')
        self.assertEqual(response.status_code,200)
        self.assertIn(b'5.00',response.data)
        self.assertIn(b'NON-FOOD has the highest',response.data)
        self.assertNotIn(b'39.50',response.data)

    def test_untrusted_csv_labels_are_escaped_in_html_and_chart_json(self):
        rows=fixture_rows();rows[2][0]['COMMODITY']='</script><script>alert("bad")</script>'
        replace_datasets(db.engine,validated(rows))
        response=self.client.get('/dashboard')
        self.assertEqual(response.status_code,200)
        self.assertNotIn(b'</script><script>alert',response.data)
        self.assertIn(b'&lt;/script&gt;',response.data)


@unittest.skipIf(os.environ.get("RETAIL_SKIP_ORIGINAL_DATA_TESTS") == "1", "Original assignment CSVs are unavailable in public CI; full local acceptance is required.")
class DashboardOriginalAcceptanceTests(unittest.TestCase):
    def test_original_data_dashboard_baseline_and_actual_findings(self):
        source=ROOT/'The_Complete_Retail_Journey_Sample'
        paths=[source/f'400_{name}.csv' for name in ('households','transactions','products')]
        def hashes():
            result=[]
            for path in paths:
                digest=hashlib.sha256()
                with path.open('rb') as f:
                    for chunk in iter(lambda:f.read(1024*1024),b''):digest.update(chunk)
                result.append(digest.hexdigest())
            return result
        before=hashes()
        data=validate_datasets(*paths)
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as folder:
            engine=create_engine('sqlite:///'+str(Path(folder)/'dashboard.db'))
            try:
                replace_datasets(engine,data)
                d=build_dashboard(engine,{})
                expected={'records':84609,'spending':Decimal('318336.86'),'baskets':8238,'households':347,'basket_value':Decimal('38.64'),'units':108513,'products':24927}
                self.assertEqual({key:d['kpis'][key] for key in expected},expected)
                self.assertEqual(d['unknown_income_households'],50)
                self.assertEqual(d['negative_spend_records'],71)
                self.assertEqual(d['kpis']['observed_dates'],68)
                self.assertEqual(len(next(c for c in d['charts'] if c['id']=='commodities')['rows']),10)
                loyalty={g['label']:g for g in d['groups']['loyalty']}
                self.assertEqual(loyalty['Y']['frequency'],Decimal('24.35'))
                self.assertEqual(loyalty['N']['frequency'],Decimal('21.91'))
                for groups in d['groups'].values():
                    self.assertEqual(sum((g['spending'] for g in groups),Decimal(0)),expected['spending'])
                print('\nDASHBOARD BASELINE:',expected,flush=True)
                print('DASHBOARD FINDINGS:',d['insights'],flush=True)
            finally:engine.dispose()
        self.assertEqual(hashes(),before)


if __name__=='__main__':unittest.main(verbosity=2)
