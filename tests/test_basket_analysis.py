"""Pairwise formulas, local integration, and independent original-CSV checks."""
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
from src.basket_analysis import (FilterError, MiningLimitError, basket_query,
    build_basket_analysis, mine_pairs, prepare_baskets, recommendations, thresholds)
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
    h=[{'HSHD_NUM':'10','L':'Y',**{c:'null' for c in SCHEMAS['households'][2:]}}]
    p=[{'PRODUCT_NUM':str(i),'DEPARTMENT':dept,'COMMODITY':comm,'BRAND_TY':'NATIONAL','NATURAL_ORGANIC_FLAG':'N'}
       for i,comm,dept in ((1,'A','FOOD'),(2,'A','FOOD'),(3,'B','FOOD'),(4,'C','NON-FOOD'),(5,'B','FOOD'))]
    rows=[(1,1,'2018-08-25','EAST','1',1),(1,2,'2018-08-25','EAST','2',2),(1,3,'2018-08-25','EAST','1',1),
          (2,1,'2019-09-24','WEST','1',1),(2,4,'2019-09-24','WEST','1',1),
          (3,3,'2019-08-25','EAST','1',1),(3,5,'2019-08-25','EAST','1',1),
          (4,4,'2019-08-25','EAST','0',1),(4,3,'2019-08-25','EAST','-1',1),
          (5,1,'2019-08-25','EAST','1',0),(6,1,'2019-08-24','EAST','999',1),(7,1,'2019-08-25','EAST','-1',-1)]
    t=[dict(zip(SCHEMAS['transactions'],(str(b),'10',day,str(i),spend,str(units),region,'34',day[:4]))) for b,i,day,region,spend,units in rows]
    return h,t,p


def serialized(table,records):
    stream=io.StringIO(newline='');writer=csv.DictWriter(stream,fieldnames=SCHEMAS[table]);writer.writeheader();writer.writerows(records)
    return stream.getvalue().encode()


def validated(rows=None):
    h,t,p=rows or fixture_rows()
    return validate_datasets(io.BytesIO(serialized('households',h)),io.BytesIO(serialized('transactions',t)),io.BytesIO(serialized('products',p)))


def loose(**extra):
    return dict(min_support='0',min_confidence='0',min_lift='0',min_count='1',**extra)


class PairFormulaTests(unittest.TestCase):
    def setUp(self):
        self.baskets={'1':['A','A','B'],'2':{'A','B'},'3':{'A','C'},'4':{'A'},'5':{'C'}}

    def test_hand_calculated_support_confidence_lift_and_direction(self):
        mined=mine_pairs(self.baskets,thresholds(loose()))
        rules={(r['antecedent'],r['consequent']):r for r in mined['rules']}
        ab,ba=rules['A','B'],rules['B','A']
        self.assertEqual((ab['antecedent_count'],ab['consequent_count'],ab['co_count']),(4,2,2))
        self.assertEqual(ab['antecedent_support'],Decimal('.8'))
        self.assertEqual(ab['consequent_support'],Decimal('.4'))
        self.assertEqual(ab['support'],Decimal('.4'))
        self.assertEqual(ab['confidence'],Decimal('.5'))
        self.assertEqual(ba['confidence'],Decimal('1'))
        self.assertEqual(ab['lift'],Decimal('1.25'))
        self.assertEqual(ab['lift'],ba['lift'])
        self.assertEqual(mined['item_counts']['A'],4)  # repeated A never counts twice
        self.assertEqual(len(mined['rules']),4)

    def test_thresholds_are_inclusive_and_pruning_keeps_singletons_in_denominator(self):
        cfg=thresholds(dict(min_support='.4',min_confidence='.5',min_lift='1.25',min_count='2'))
        result=mine_pairs(self.baskets,cfg)
        self.assertEqual(len(result['rules']),2)
        self.assertEqual(result['required_count'],2)
        for r in result['rules']:self.assertEqual(r['support'],Decimal('.4'))
        for field,value in (('min_support','.4001'),('min_lift','1.251'),('min_count','3')):
            changed={**cfg,field:Decimal(value) if field!='min_count' else int(value)}
            self.assertEqual(mine_pairs(self.baskets,changed)['rules'],[])
        cfg['min_confidence']=Decimal('.75')
        self.assertEqual([(r['antecedent'],r['consequent']) for r in mine_pairs(self.baskets,cfg)['rules']],[('B','A')])

    def test_empty_singletons_and_no_pairs(self):
        for baskets in ({},{'1':{'A'}},{'1':{'A'},'2':{'B'}}):
            self.assertEqual(mine_pairs(baskets,thresholds(loose()))['rules'],[])

    def test_numeric_controls_and_duplicates_are_validated(self):
        for key,value in (('min_support','nan'),('min_support','1.1'),('min_confidence','-1'),('min_lift','Infinity'),('min_count','0'),('min_count','1.1'),('limit','101'),('level','anything')):
            with self.subTest(key=key,value=value),self.assertRaises(FilterError):thresholds({key:value})
        with self.assertRaises(FilterError):thresholds(MultiDict([('limit','1'),('limit','2')]))

    def test_pair_work_guard_rejects_without_partial_results(self):
        with patch('src.basket_analysis.MAX_PAIR_VISITS',1),self.assertRaises(MiningLimitError):
            mine_pairs(self.baskets,thresholds(loose()))

    def test_recommendations_need_evidence_and_do_not_duplicate_reverse_pairs(self):
        rare={str(i):{'A','B'} if i<20 else {'C'} for i in range(100)}
        self.assertEqual(recommendations(mine_pairs(rare,thresholds(loose()))['rules'],100),[])
        supported={str(i):{'A','B'} if i<40 else {'C'} for i in range(100)}
        result=recommendations(mine_pairs(supported,thresholds(loose()))['rules'],100)
        self.assertEqual(len(result),1)
        self.assertIn('40 of 100',result[0]['evidence'])
        self.assertIn('100.00%',result[0]['evidence'])


class BasketDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://');replace_datasets(self.engine,validated())

    def tearDown(self):self.engine.dispose()

    def test_purchase_policy_deduplication_and_level_counts(self):
        b=build_basket_analysis(self.engine,loose())
        self.assertEqual(b['kpis'],dict(baskets=3,multi_item=2,items=3,rules=4))
        self.assertEqual((b['positive_records'],b['excluded_records'],b['excluded_baskets']),(7,4,3))
        self.assertEqual((b['commodity_multi_item'],b['product_multi_item']),(2,3))
        product=build_basket_analysis(self.engine,loose(level='product'))
        self.assertEqual(product['kpis']['baskets'],3)
        self.assertEqual(product['kpis']['multi_item'],3)
        self.assertEqual(product['kpis']['items'],5)
        with self.engine.connect() as c:
            self.assertEqual(c.execute(text('SELECT COUNT(*) FROM transactions')).scalar_one(),11)
            self.assertEqual(c.execute(text('SELECT COUNT(*) FROM transactions WHERE SPEND < 0')).scalar_one(),2)

    def test_deduplication_even_if_input_has_repeated_product_rows(self):
        rows=[dict(BASKET_NUM='1',PRODUCT_NUM='1',commodity='A',SPEND=Decimal(1),UNITS=1)]*3
        baskets,count=prepare_baskets(rows,'product')
        self.assertEqual(count,3);self.assertEqual(baskets,{'1':{'1'}})

    def test_all_population_filters_combined(self):
        args={**loose(),'year':'2018','month':'8','region':'EAST','department':'FOOD'}
        b=build_basket_analysis(self.engine,args)
        self.assertEqual(b['kpis']['baskets'],1)
        self.assertEqual(b['kpis']['multi_item'],1)
        self.assertEqual(b['kpis']['rules'],2)
        self.assertTrue(all(r['support']==1 for r in b['rules']))
        b=build_basket_analysis(self.engine,{**loose(),'year':'2019','month':'9','region':'WEST','department':'FOOD'})
        self.assertEqual(b['kpis']['baskets'],1);self.assertEqual(b['kpis']['multi_item'],0)
        self.assertEqual(b['rules'],[])

    def test_invalid_filters_and_empty_selection(self):
        with self.assertRaises(FilterError):build_basket_analysis(self.engine,{'year':'2020'})
        b=build_basket_analysis(self.engine,{'year':'2018','region':'WEST'})
        self.assertEqual(b['kpis']['baskets'],0);self.assertEqual(b['charts'],[]);self.assertEqual(b['recommendations'],[])

    def test_no_qualifying_rules_and_display_limit(self):
        b=build_basket_analysis(self.engine,{})
        self.assertEqual(b['kpis']['rules'],0)
        b=build_basket_analysis(self.engine,loose(limit='1'))
        self.assertEqual(b['kpis']['rules'],4);self.assertEqual(len(b['rules']),1)
        self.assertEqual(b['kpis']['baskets'],3)

    def test_sql_date_predicate_is_defense_in_depth(self):
        _,_,_,t=retail_tables(self.engine)
        record={**validated().transactions[0],'BASKET_NUM':'00000999','PURCHASE_':date(2019,8,24),'YEAR':2019}
        with self.engine.begin() as c:
            c.execute(text('PRAGMA ignore_check_constraints=ON'));c.execute(t.insert(),record);c.execute(text('PRAGMA ignore_check_constraints=OFF'))
        self.assertEqual(build_basket_analysis(self.engine,loose())['kpis']['baskets'],3)

    def test_empty_database_and_sql_server_compilation(self):
        _,h,p,t=retail_tables(self.engine)
        with self.engine.begin() as c:
            for table in (t,p,h):c.execute(table.delete())
        self.assertEqual(build_basket_analysis(self.engine,{})['kpis']['baskets'],0)
        class Azure: dialect=mssql.dialect()
        sql=str(basket_query(Azure()).compile(dialect=mssql.dialect()))
        self.assertIn('dbo.transactions',sql);self.assertIn('DATEPART(day,',sql)


class BasketWebTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True,RETAIL_ADMIN_USERS={'admin'})
        self.ctx=app.app_context();self.ctx.push();db.session.remove()
        retail_tables(db.engine)[0].drop_all(db.engine);db.drop_all();db.create_all()
        replace_datasets(db.engine,validated());self.client=csrf_client(app)
        self.client.post('/register',data={'username':'admin','email':'admin@example.com','password':'password123'})

    def tearDown(self):db.session.remove();self.ctx.pop()

    def test_authentication_navigation_policy_and_rule_table(self):
        response=self.client.get('/basket-analysis',query_string=loose())
        self.assertEqual(response.status_code,200)
        for text_ in (b'Support denominator',b'Co-purchases',b'Confidence A',b'purchase policy'):
            self.assertIn(text_,response.data)
        self.assertEqual(response.data.count(b'class="kpi-card"'),4)
        self.assertIn(b'Co-purchase relationships',response.data)
        self.assertIn(b'Basket Analysis',self.client.get('/').data)
        self.assertEqual(response.headers['Cache-Control'],'private, no-store')
        self.client.post('/logout');self.assertEqual(self.client.get('/basket-analysis').status_code,302)

    def test_invalid_empty_and_safe_database_errors(self):
        self.assertEqual(self.client.get('/basket-analysis?min_count=-1').status_code,400)
        response=self.client.get('/basket-analysis')
        self.assertIn(b'No qualifying rules',response.data);self.assertIn(b'More evidence needed',response.data)
        with patch('src.app.build_basket_analysis',side_effect=RuntimeError('Password=NEVER_EXPOSE')):
            response=self.client.get('/basket-analysis')
        self.assertEqual(response.status_code,503);self.assertNotIn(b'NEVER_EXPOSE',response.data)

    def test_next_request_observes_successful_csv_upload(self):
        self.client.get('/upload')
        with self.client.session_transaction() as s:token=s['upload_csrf']
        h,t,p=fixture_rows();t=t[:3]
        form={'csrf_token':token,'households':(io.BytesIO(serialized('households',h)),'h.csv'),
              'transactions':(io.BytesIO(serialized('transactions',t)),'t.csv'),'products':(io.BytesIO(serialized('products',p)),'p.csv')}
        self.assertEqual(self.client.post('/upload',data=form).status_code,302)
        b=build_basket_analysis(db.engine,loose());self.assertEqual(b['kpis']['baskets'],1)
        self.assertEqual(b['kpis']['rules'],2)
        self.assertEqual(self.client.get('/basket-analysis',query_string=loose()).status_code,200)
        self.assertEqual(self.client.get('/dashboard').status_code,200)


@unittest.skipIf(os.environ.get("RETAIL_SKIP_ORIGINAL_DATA_TESTS") == "1", "Original assignment CSVs are unavailable in public CI; full local acceptance is required.")
class BasketOriginalAcceptanceTests(unittest.TestCase):
    def test_independent_csv_counts_and_rule_intersections(self):
        source=ROOT/'The_Complete_Retail_Journey_Sample'
        with (source/'400_products.csv').open(newline='',encoding='utf-8-sig') as f:
            reader=csv.reader(f);headers=[h.strip() for h in next(reader)]
            product_commodities={r[0].strip():r[headers.index('COMMODITY')].strip() for r in reader}
        commodities=defaultdict(set);products=defaultdict(set);dates={};selected=positive=0;all_baskets=set()
        with (source/'400_transactions.csv').open(newline='',encoding='utf-8-sig') as f:
            reader=csv.reader(f);headers=[h.strip() for h in next(reader)]
            for values in reader:
                r=dict(zip(headers,(v.strip() for v in values)))
                raw=r['PURCHASE_']
                if raw not in dates:dates[raw]=datetime.strptime(raw,'%d-%b-%y').date()
                d=dates[raw]
                # Independent expression, not the application's eligibility function.
                if d.month not in (8,9,10,11,12) or d.day < {8:25,9:24,10:25,11:24,12:25}[d.month]:continue
                selected+=1;all_baskets.add(r['BASKET_NUM'])
                if Decimal(r['SPEND'])<=0 or int(r['UNITS'])<=0:continue
                positive+=1;products[r['BASKET_NUM']].add(r['PRODUCT_NUM'])
                commodities[r['BASKET_NUM']].add(product_commodities[r['PRODUCT_NUM']])
        independent=dict(selected=selected,positive=positive,baskets=len(products),commodity_multi=sum(len(s)>1 for s in commodities.values()),product_multi=sum(len(s)>1 for s in products.values()),products=len(set.union(*products.values())),commodities=len(set.union(*commodities.values())),excluded_baskets=len(all_baskets)-len(products))
        self.assertEqual(independent,dict(selected=84609,positive=84233,baskets=8201,commodity_multi=6553,product_multi=7048,products=24877,commodities=42,excluded_baskets=37))
        data=validate_datasets(source/'400_households.csv',source/'400_transactions.csv',source/'400_products.csv')
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as folder:
            engine=create_engine('sqlite:///'+str(Path(folder)/'basket.db'))
            try:
                replace_datasets(engine,data)
                b=build_basket_analysis(engine,{})
                self.assertEqual(b['kpis'],dict(baskets=8201,multi_item=6553,items=42,rules=191))
                self.assertEqual(b['positive_records'],positive)
                p=build_basket_analysis(engine,{'level':'product'})
                self.assertEqual(p['kpis'],dict(baskets=8201,multi_item=7048,items=24877,rules=0))
                self.assertEqual(b['rules'][0]['antecedent'],'BULK PRODUCTS');self.assertEqual(b['rules'][0]['consequent'],'DELI')
                for rule in b['rules'][:10]:
                    a,c=rule['antecedent'],rule['consequent']
                    na=sum(a in s for s in commodities.values());nb=sum(c in s for s in commodities.values());nab=sum(a in s and c in s for s in commodities.values())
                    self.assertEqual((rule['antecedent_count'],rule['consequent_count'],rule['co_count']),(na,nb,nab))
                    self.assertEqual(rule['support'],Decimal(nab)/8201)
                    self.assertEqual(rule['confidence'],Decimal(nab)/na)
                    self.assertEqual(rule['lift'],Decimal(nab)*8201/(na*nb))
                print('\nINDEPENDENT BASKET COUNTS:',independent,flush=True)
                print('TOP 10 RULES:',b['rules'][:10],flush=True)
            finally:engine.dispose()


if __name__=='__main__':unittest.main(verbosity=2)
