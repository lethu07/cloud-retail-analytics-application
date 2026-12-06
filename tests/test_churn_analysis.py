"""Heuristic math, comparable coverage, local web integration and raw CSV checks."""
import csv
import io
import os
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.dialects import mssql
from werkzeug.datastructures import MultiDict
from src.churn_analysis import (FilterError, build_churn_analysis, category, churn_query,
    comparable_windows, decline, percentage_change, risk_score, sensitivity)
from src.retail_data import SCHEMAS, validate_datasets
from src.retail_store import replace_datasets, retail_tables

ROOT=Path(__file__).resolve().parents[1]
ARTIFACTS=ROOT/'.test-artifacts';ARTIFACTS.mkdir(exist_ok=True)
tempfile.tempdir=str(ARTIFACTS)
os.environ['DATABASE_URL']='sqlite://'
os.environ['SECRET_KEY']='local-tests-only-secret'
os.environ['RETAIL_ADMIN_USERS']='admin'
from security_client import csrf_client, ensure_isolated
from src.app import app, db
ensure_isolated(app)


def fixture_rows():
    h=[{'HSHD_NUM':str(i),'L':'N' if i==2 else 'Y',**{c:'null' for c in SCHEMAS['households'][2:]}} for i in range(1,8)]
    p=[{'PRODUCT_NUM':'1','DEPARTMENT':'FOOD','COMMODITY':'DAIRY','BRAND_TY':'NATIONAL','NATURAL_ORGANIC_FLAG':'N'}]
    events=[(1,'2018-08-25','100'),(1,'2018-09-24','100'),(1,'2019-08-25','50'),(1,'2019-09-24','50'),
            (2,'2018-08-25','100'),(2,'2018-09-24','100'),(3,'2019-08-25','25'),(3,'2019-09-24','25'),
            (5,'2018-08-25','100'),(5,'2019-08-25','10'),(6,'2018-08-25','10'),(6,'2018-09-24','10'),
            (6,'2018-08-25','-50'),(6,'2019-09-24','10'),(7,'2018-08-25','-5'),(7,'2019-09-24','-2'),
            (2,'2018-08-24','999')]
    t=[dict(zip(SCHEMAS['transactions'],(str(b),str(i),day,'1',spend,'1' if Decimal(spend)>0 else '-1','EAST','34',day[:4]))) for b,(i,day,spend) in enumerate(events,1)]
    return h,t,p


def serialized(table,records):
    s=io.StringIO(newline='');w=csv.DictWriter(s,fieldnames=SCHEMAS[table]);w.writeheader();w.writerows(records)
    return s.getvalue().encode()


def validated(rows=None):
    h,t,p=rows or fixture_rows()
    return validate_datasets(io.BytesIO(serialized('households',h)),io.BytesIO(serialized('transactions',t)),io.BytesIO(serialized('products',p)))


class RiskMathTests(unittest.TestCase):
    def test_hand_calculated_weighted_score(self):
        r=risk_score(dict(baskets=10,spending=Decimal('100'),active=4),dict(baskets=5,spending=Decimal('50'),active=2),5,2)
        self.assertEqual(r['components'],dict(frequency=Decimal(50),spending=Decimal(50),windows=Decimal(50),inactivity=Decimal(40)))
        self.assertEqual(r['score'],Decimal('48.50'));self.assertEqual(r['category'],'Medium')

    def test_threshold_boundaries_and_configured_cutoffs(self):
        for value,expected in (('0','Low'),('29.99','Low'),('30','Medium'),('59.99','Medium'),('60','High'),('100','High')):
            self.assertEqual(category(Decimal(value)),expected)
        self.assertEqual(category(Decimal('50'),20,50),'High')
        self.assertEqual(category(Decimal('0'),0,1),'Medium')

    def test_improvements_clipping_and_component_bounds(self):
        p=dict(baskets=10,spending=Decimal(100),active=4)
        r=risk_score(p,dict(baskets=20,spending=Decimal(200),active=5),5,0)
        self.assertEqual(r['score'],Decimal(0))
        r=risk_score(p,dict(baskets=0,spending=Decimal(-200),active=0),5,9)
        self.assertEqual(r['score'],Decimal(100))
        self.assertTrue(all(0<=v<=100 for v in r['components'].values()))
        self.assertEqual(decline(10,20),0);self.assertEqual(decline(10,-10),100)

    def test_zero_negative_baselines_and_new_households_not_scored(self):
        for spending in (Decimal(0),Decimal(-10)):
            r=risk_score(dict(baskets=2,spending=spending,active=2),dict(baskets=1,spending=Decimal(20),active=1),5,1)
            self.assertIsNone(r['score']);self.assertEqual(r['category'],'Insufficient History');self.assertIsNone(r['components']['spending'])
            self.assertIsNone(percentage_change(spending,20))
        for baskets,active,label in ((0,0,'Not Scored'),(1,1,'Insufficient History'),(4,1,'Insufficient History')):
            r=risk_score(dict(baskets=baskets,spending=Decimal(100),active=active),dict(baskets=0,spending=Decimal(0),active=0),5,5)
            self.assertIsNone(r['score']);self.assertEqual(r['category'],label)

    def test_insufficient_comparison_and_sensitivity(self):
        r=risk_score(dict(baskets=10,spending=Decimal(100),active=1),dict(baskets=0,spending=Decimal(0),active=0),1,1)
        self.assertIsNone(r['score']);self.assertEqual(r['category'],'Not Scored')
        rows=[{'score':Decimal(v)} for v in ('15','25','55','65','100')]+[{'score':None}]
        s=sensitivity(rows,30,60)
        self.assertEqual([(r['low'],r['medium_count'],r['high_count']) for r in s],[(1,1,3),(2,1,2),(2,2,1)])
        for m,h in ((0,1),(99,100)):
            self.assertTrue(all(0<=r['medium']<r['high']<=100 for r in sensitivity(rows,m,h)))


class ChurnDatabaseTests(unittest.TestCase):
    def setUp(self):self.engine=create_engine('sqlite://');replace_datasets(self.engine,validated())
    def tearDown(self):self.engine.dispose()

    def test_segments_features_recommendations_and_missing_demographics(self):
        b=build_churn_analysis(self.engine,{})
        by={r['household']:r for r in b['rows']}
        self.assertEqual(b['segments'],{'Repeat observed':3,'Previous period only':1,'Current period only':1,'Never observed':1,'No comparable positive purchases':1})
        self.assertEqual((b['kpis']['low'],b['kpis']['medium'],b['kpis']['high'],b['kpis']['insufficient'],b['kpis']['not_scored']),(1,0,1,2,3))
        r=by['0001'];self.assertEqual(r['score'],Decimal(15));self.assertEqual(r['spending_change'],Decimal(-50));self.assertEqual(r['frequency_change'],0)
        self.assertEqual(r['last_purchase'],date(2019,9,24));self.assertEqual(r['last_window'],'2019-09');self.assertEqual(r['trailing'],0)
        self.assertIsNone(r['profile']['INCOME_RANGE']);self.assertIn('value-oriented',r['recommendation']['action'])
        self.assertEqual(by['0002']['trailing'],2);self.assertEqual(by['0002']['score'],Decimal(100));self.assertIn('re-engagement',by['0002']['recommendation']['action'])
        self.assertIn('onboarding',by['0003']['recommendation']['action']);self.assertIn('permissions',by['0004']['recommendation']['action'])
        self.assertIsNone(by['0006']['spending_change']);self.assertEqual(by['0006']['previous']['spending'],Decimal(-30))
        self.assertEqual(b['kpis']['high_historical_spending'],Decimal(200))
        self.assertEqual((b['canonical']['baseline'],b['canonical']['current'],b['canonical']['repeat']),(5,5,4))
        self.assertEqual((b['activity']['baseline'],b['activity']['current'],b['activity']['repeat']),(4,4,3))
        self.assertEqual(len(b['charts']),6)

    def test_zero_spend_and_zero_quantity_keep_net_values_without_purchase_activity(self):
        h,t,p=fixture_rows()
        t.append({**t[0],'BASKET_NUM':'98','HSHD_NUM':'4','PURCHASE_':'2018-09-24','SPEND':'0','YEAR':'2018','UNITS':'1'})
        t.append({**t[0],'BASKET_NUM':'99','HSHD_NUM':'4','PURCHASE_':'2019-08-25','SPEND':'10','YEAR':'2019','UNITS':'0'})
        replace_datasets(self.engine,validated((h,t,p)))
        r=next(r for r in build_churn_analysis(self.engine,{})['rows'] if r['household']=='0004')
        self.assertEqual((r['previous']['baskets'],r['current']['baskets']),(0,0))
        self.assertEqual(r['current']['spending'],Decimal(10))
        self.assertIsNone(r['score']);self.assertEqual(r['segment'],'No comparable positive purchases')

    def test_chart_cutoffs_and_complete_histogram_bins(self):
        b=build_churn_analysis(self.engine,{'medium_threshold':'20','high_threshold':'50'})
        chart=next(c for c in b['charts'] if c['id']=='scores')['figure']
        self.assertEqual([shape['x0'] for shape in chart['layout']['shapes']],[20,50])
        counts=chart['data'][0]['y']
        self.assertEqual(sum(counts),sum(r['score'] is not None for r in b['rows']))
        self.assertEqual(counts[-1],1)  # score 100 is fully represented in the final bin

    def test_matching_day_coverage_excludes_unshared_dates_and_unobserved_windows(self):
        h,t,p=fixture_rows()
        t.append({**t[0],'BASKET_NUM':'99','HSHD_NUM':'2','PURCHASE_':'2018-08-26','SPEND':'100'})
        t.append({**t[0],'BASKET_NUM':'100','HSHD_NUM':'2','PURCHASE_':'2018-12-25','SPEND':'100'})
        replace_datasets(self.engine,validated((h,t,p)))
        b=build_churn_analysis(self.engine,{})
        self.assertEqual([w['month'] for w in b['windows']],[8,9])
        self.assertEqual(b['windows'][0]['days'],[25])
        r=next(r for r in b['rows'] if r['household']=='0002')
        self.assertEqual(r['previous']['spending'],Decimal(200));self.assertEqual(r['trailing'],2)
        self.assertEqual(r['last_purchase'],date(2018,9,24))

    def test_partial_comparison_is_unscored_and_later_years_work(self):
        h,t,p=fixture_rows()
        for r in t:
            if r['PURCHASE_']=='2019-09-24':r['PURCHASE_']='2019-09-25'
        replace_datasets(self.engine,validated((h,t,p)))
        b=build_churn_analysis(self.engine,{})
        self.assertFalse(b['valid']);self.assertEqual(len(b['windows']),1);self.assertTrue(all(r['score'] is None for r in b['rows']))
        h,t,p=fixture_rows()
        for r in t:
            r['PURCHASE_']=r['PURCHASE_'].replace('2018','2022').replace('2019','2023');r['YEAR']=r['PURCHASE_'][:4]
        replace_datasets(self.engine,validated((h,t,p)))
        b=build_churn_analysis(self.engine,{})
        self.assertEqual((b['config']['baseline_year'],b['config']['comparison_year']),(2022,2023));self.assertTrue(b['valid'])

    def test_filters_preserve_global_coverage_and_sensitivity_cohort(self):
        b=build_churn_analysis(self.engine,{'risk':'High'})
        self.assertEqual(b['kpis']['households'],1)
        self.assertEqual(b['sensitivity'][1]['low'],1)  # risk filter is excluded from sensitivity cohort
        c=build_churn_analysis(self.engine,{'loyalty':'N','risk':'High','household':' 2 '})
        self.assertEqual([r['household'] for r in c['rows']],['0002']);self.assertEqual(c['windows'],b['windows'])
        self.assertEqual(build_churn_analysis(self.engine,{'household':'999'})['rows'],[])
        for args in ({'baseline_year':'2019','comparison_year':'2018'},{'baseline_year':'2020'},{'high_threshold':'30'},{'medium_threshold':'nan'}, {'risk':'Churned'},{'loyalty':'X'},{'household':'abc'},MultiDict([('risk','Low'),('risk','High')])):
            with self.subTest(args=args),self.assertRaises(FilterError):build_churn_analysis(self.engine,args)

    def test_empty_and_single_year_datasets(self):
        h,t,p=fixture_rows();t=[r for r in t if r['YEAR']=='2018']
        replace_datasets(self.engine,validated((h,t,p)))
        b=build_churn_analysis(self.engine,{})
        self.assertFalse(b['valid']);self.assertEqual(b['charts'],[]);self.assertTrue(all(r['score'] is None for r in b['rows']))
        _,h,p,t=retail_tables(self.engine)
        with self.engine.begin() as c:
            for table in (t,p,h):c.execute(table.delete())
        b=build_churn_analysis(self.engine,{})
        self.assertEqual(b['rows'],[]);self.assertEqual(b['years'],[])

    def test_sql_predicate_and_sql_server_compilation(self):
        _,_,_,t=retail_tables(self.engine)
        record={**validated().transactions[0],'BASKET_NUM':'999','PURCHASE_':date(2019,8,24),'YEAR':2019,'SPEND':Decimal(999)}
        with self.engine.begin() as c:
            c.execute(text('PRAGMA ignore_check_constraints=ON'));c.execute(t.insert(),record);c.execute(text('PRAGMA ignore_check_constraints=OFF'))
        b=build_churn_analysis(self.engine,{})
        self.assertEqual(b['windows'][0]['days'],[25])
        class Azure: dialect=mssql.dialect()
        sql=str(churn_query(Azure()).compile(dialect=mssql.dialect()))
        self.assertIn('LEFT OUTER JOIN',sql);self.assertIn('DATEPART(day,',sql)


class ChurnWebTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True,RETAIL_ADMIN_USERS={'admin'})
        self.ctx=app.app_context();self.ctx.push();db.session.remove();retail_tables(db.engine)[0].drop_all(db.engine);db.drop_all();db.create_all()
        replace_datasets(db.engine,validated());self.client=csrf_client(app)
        self.client.post('/register',data={'username':'admin','email':'admin@example.com','password':'password123'})
    def tearDown(self):db.session.remove();self.ctx.pop()

    def test_authentication_page_table_profiles_and_navigation(self):
        response=self.client.get('/customer-churn')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.data.count(b'class="kpi-card"'),7)
        for value in (b'Threshold sensitivity',b'Spending decline score',b'Trailing observed gaps',b'Unknown',b'not predicted revenue loss',b'risk-table-search'):
            self.assertIn(value,response.data)
        self.assertEqual(response.headers['Cache-Control'],'private, no-store')
        self.assertIn(b'Customer Churn Analysis',self.client.get('/').data)
        self.client.post('/logout');self.assertEqual(self.client.get('/customer-churn').status_code,302)

    def test_invalid_filters_empty_results_and_safe_database_errors(self):
        self.assertEqual(self.client.get('/customer-churn?high_threshold=-1').status_code,400)
        self.assertIn(b'No matching households',self.client.get('/customer-churn?household=999').data)
        with patch('src.app.build_churn_analysis',side_effect=RuntimeError('Password=NEVER_EXPOSE')):
            response=self.client.get('/customer-churn')
        self.assertEqual(response.status_code,503);self.assertNotIn(b'NEVER_EXPOSE',response.data)

    def test_upload_recalculates_risk_and_prior_features_still_work(self):
        self.client.get('/upload')
        with self.client.session_transaction() as s:token=s['upload_csrf']
        h,t,p=fixture_rows();t=[r for r in t if r['HSHD_NUM']!='2']
        form={'csrf_token':token,'households':(io.BytesIO(serialized('households',h)),'h.csv'),
              'transactions':(io.BytesIO(serialized('transactions',t)),'t.csv'),'products':(io.BytesIO(serialized('products',p)),'p.csv')}
        self.assertEqual(self.client.post('/upload',data=form).status_code,302)
        b=build_churn_analysis(db.engine,{})
        self.assertEqual(b['kpis']['high'],0);self.assertEqual(b['kpis']['high_historical_spending'],0)
        for path in ('/customer-churn','/dashboard','/basket-analysis'):
            self.assertEqual(self.client.get(path).status_code,200)


@unittest.skipIf(os.environ.get("RETAIL_SKIP_ORIGINAL_DATA_TESTS") == "1", "Original assignment CSVs are unavailable in public CI; full local acceptance is required.")
class ChurnOriginalAcceptanceTests(unittest.TestCase):
    def test_independent_csv_diagnostics_features_and_actual_risk_counts(self):
        source=ROOT/'The_Complete_Retail_Journey_Sample'
        with (source/'400_households.csv').open(newline='',encoding='utf-8-sig') as f:
            reader=csv.reader(f);next(reader);households={r[0].strip() for r in reader}
        canonical={2018:set(),2019:set()};positive={2018:set(),2019:set()};dates={}
        behavior=defaultdict(lambda:dict(spending=Decimal(0),baskets=set(),windows=set()))
        with (source/'400_transactions.csv').open(newline='',encoding='utf-8-sig') as f:
            reader=csv.reader(f);headers=[h.strip() for h in next(reader)]
            for values in reader:
                r=dict(zip(headers,(v.strip() for v in values)));raw=r['PURCHASE_']
                if raw not in dates:dates[raw]=datetime.strptime(raw,'%d-%b-%y').date()
                day=dates[raw]
                if day.month not in (8,9,10,11,12) or day.day<{8:25,9:24,10:25,11:24,12:25}[day.month]:continue
                canonical[day.year].add(r['HSHD_NUM']);s=behavior[r['HSHD_NUM'],day.year];s['spending']+=Decimal(r['SPEND'])
                if Decimal(r['SPEND'])>0 and int(r['UNITS'])>0:
                    positive[day.year].add(r['HSHD_NUM']);s['baskets'].add(r['BASKET_NUM']);s['windows'].add(day.month)
        expected=dict(baseline=335,current=336,repeat=324,previous_only=11,current_only=12,never_eligible=53)
        independent=dict(baseline=len(canonical[2018]),current=len(canonical[2019]),repeat=len(canonical[2018]&canonical[2019]),previous_only=len(canonical[2018]-canonical[2019]),current_only=len(canonical[2019]-canonical[2018]),never_eligible=len(households-canonical[2018]-canonical[2019]))
        self.assertEqual(independent,expected);self.assertEqual(canonical,positive)
        data=validate_datasets(source/'400_households.csv',source/'400_transactions.csv',source/'400_products.csv')
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as folder:
            engine=create_engine('sqlite:///'+str(Path(folder)/'churn.db'))
            try:
                replace_datasets(engine,data);b=build_churn_analysis(engine,{})
                self.assertEqual({k:b['canonical'][k] for k in expected},expected)
                self.assertEqual(b['canonical'],b['activity'])
                self.assertEqual(b['kpis'],dict(households=400,baseline=335,repeat=324,high=7,medium=34,low=284,insufficient=10,not_scored=65,repeat_rate=Decimal(324)*100/335,high_historical_spending=Decimal('2248.16')))
                self.assertEqual([w['month'] for w in b['windows']],[8,9,10,11,12]);self.assertEqual(sum(len(w['days']) for w in b['windows']),34)
                self.assertEqual(b['windows'][-1]['days'],[26,27,28,29,30,31])
                self.assertEqual({r['household'] for r in b['top_high']},{'4879','0812','1358','2337','4851','3274','0196'})
                for row in b['rows']:
                    for name,year in (('previous',2018),('current',2019)):
                        independent=behavior[row['household'],year]
                        self.assertEqual(row[name],dict(spending=independent['spending'],baskets=len(independent['baskets']),active=len(independent['windows'])))
                    if row['segment'] in ('Current period only','Never observed'):self.assertIsNone(row['score'])
                self.assertEqual([(s['low'],s['medium_count'],s['high_count']) for s in b['sensitivity']],[(254,62,9),(284,34,7),(306,15,4)])
                print('\nCHURN CANONICAL:',b['canonical'],'ACTIVITY:',b['activity'],flush=True)
                print('CHURN KPIS:',b['kpis'],'SEGMENTS:',b['segments'],'SENSITIVITY:',b['sensitivity'],flush=True)
                print('HIGH RISK:',[(r['household'],r['score'],r['previous'],r['current'],r['trailing']) for r in b['top_high']],flush=True)
            finally:engine.dispose()


if __name__=='__main__':unittest.main(verbosity=2)
