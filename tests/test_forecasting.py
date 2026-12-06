"""Deterministic forecasting tests; actual external retrieval is verified separately."""
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from sqlalchemy import create_engine, text
from sqlalchemy.dialects import mssql
from werkzeug.datastructures import MultiDict
from holiday_fixtures import response
from src.holiday_calendar import (CalendarError, URL, cached_year, download, load_calendar, parse_records)
from src.demand_forecasting import (FilterError, build_forecasting, chronological_split, error_metrics,
    evaluate_models, feature_frame, forecast_query, join_calendar, ridge_pipeline)
from src.retail_data import SCHEMAS, validate_datasets
from src.retail_store import replace_datasets, retail_tables

ROOT=Path(__file__).resolve().parents[1];ARTIFACTS=ROOT/'.test-artifacts';ARTIFACTS.mkdir(exist_ok=True)
tempfile.tempdir=str(ARTIFACTS)
os.environ['DATABASE_URL']='sqlite://';os.environ['SECRET_KEY']='local-tests-only-secret';os.environ['RETAIL_ADMIN_USERS']='admin'
from security_client import csrf_client, ensure_isolated
from src.app import app, db
ensure_isolated(app)


def calendar_fixture(years):
    merged={}
    for year in sorted({y+d for y in years for d in (-1,0,1)}):
        for row in parse_records(response(year),year):merged[row['date'],row['name']]=row
    return dict(available=bool(years),records=sorted(merged.values(),key=lambda r:(r['date'],r['name'])),statuses=[],source='Mocked genuine historical response fields',documentation='https://nagerholidays.com/api',message='Mock calendar for deterministic tests')


def unavailable(_years):return dict(available=False,records=[],statuses=[],source='Unavailable test source',documentation='https://nagerholidays.com/api',message='External calendar unavailable; no invented data.')


def fixture_rows():
    h=[{'HSHD_NUM':'10','L':'Y',**{c:'null' for c in SCHEMAS['households'][2:]}}]
    p=[dict(PRODUCT_NUM=str(i),DEPARTMENT=dept,COMMODITY='DAIRY',BRAND_TY='NATIONAL',NATURAL_ORGANIC_FLAG='N') for i,dept in ((1,'FOOD'),(2,'NON-FOOD'))]
    records=[]
    for year in (2018,2019):
        for month,start in ((8,25),(9,24),(10,25),(11,24),(12,26)):
            end=31 if month in (8,10,12) else 30
            for day in range(start,end+1):
                d=date(year,month,day);units=100+d.weekday()*10+(20 if year==2019 else 0)
                records.append(dict(BASKET_NUM=str(len(records)+1),HSHD_NUM='10',PURCHASE_=d.isoformat(),PRODUCT_NUM='1',SPEND=str(Decimal(units)*Decimal('1.25')),UNITS=str(units),STORE_R='EAST',WEEK_NUM='34',YEAR=str(year)))
        records.append(dict(BASKET_NUM=str(len(records)+1),HSHD_NUM='10',PURCHASE_=f'{year}-08-25',PRODUCT_NUM='2',SPEND='-3.50',UNITS='-2',STORE_R='WEST',WEEK_NUM='34',YEAR=str(year)))
    records.append({**records[0],'BASKET_NUM':'9999','PURCHASE_':'2018-08-24','UNITS':'999'})
    return h,records,p


def serialized(table,rows):
    out=io.StringIO(newline='');w=csv.DictWriter(out,fieldnames=SCHEMAS[table]);w.writeheader();w.writerows(rows)
    return out.getvalue().encode()


def validated(rows=None):
    h,t,p=rows or fixture_rows()
    return validate_datasets(io.BytesIO(serialized('households',h)),io.BytesIO(serialized('transactions',t)),io.BytesIO(serialized('products',p)))


class ExternalCalendarTests(unittest.TestCase):
    def test_actual_http_request_shape_is_mocked(self):
        mock=MagicMock();mock.__enter__.return_value.read.return_value=json.dumps(response(2018)).encode()
        with patch('src.holiday_calendar.urllib.request.urlopen',return_value=mock) as request:
            self.assertEqual(download(2018),response(2018))
            self.assertEqual(request.call_args.args[0].full_url,URL.format(year=2018))
            self.assertEqual(request.call_args.kwargs['timeout'],4)

    def test_fetch_cache_preference_stale_fallback_and_corruption(self):
        now=datetime(2026,12,5,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as folder:
            fetch=MagicMock(side_effect=response)
            rows,status=cached_year(2018,folder,fetcher=fetch,now=now)
            self.assertEqual(len(rows),10);self.assertEqual(status['status'],'Retrieved')
            fail=MagicMock(side_effect=OSError('NEVER_EXPOSE'))
            self.assertEqual(cached_year(2018,folder,fetcher=fail,now=now)[1]['status'],'Cached');fail.assert_not_called()
            rows,status=cached_year(2018,folder,fetcher=fail,now=now+timedelta(days=100))
            self.assertEqual(len(rows),10);self.assertIn('fallback',status['status']);self.assertNotIn('NEVER_EXPOSE',status['status'])
            path=Path(folder)/'US-2018.json';payload=json.loads(path.read_text());payload['records'][0]['date']='2018-02-30';path.write_text(json.dumps(payload))
            rows,status=cached_year(2018,folder,fetcher=fail,now=now)
            self.assertEqual(rows,[]);self.assertIsNone(status['retrieved_at'])

    def test_missing_cache_failure_does_not_generate_holidays(self):
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as folder:
            result=load_calendar([2018,2019],folder,fetcher=MagicMock(side_effect=OSError('failure')))
            self.assertFalse(result['available']);self.assertEqual(result['records'],[])
            self.assertEqual([s['year'] for s in result['statuses']],[2017,2018,2019,2020])

    def test_date_parsing_federal_filter_and_observed_dates(self):
        rows=response(2018)+[dict(date='2018-03-30',localName='Good Friday',name='Good Friday',countryCode='US',types=['Public'])]
        parsed=parse_records(rows,2018)
        self.assertEqual(len(parsed),10);self.assertNotIn('Good Friday',[r['name'] for r in parsed])
        self.assertEqual(next(r['date'] for r in parsed if r['name']=='Veterans Day'),date(2018,11,12))
        for raw in ([],[dict(date='2018-02-30',localName='Christmas Day',name='Christmas Day',countryCode='US',types=['Public'])],{'wrong':'schema'}):
            with self.assertRaises(CalendarError):parse_records(raw,2018)

    def test_additional_years_and_year_boundary_join(self):
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as folder:
            fetch=MagicMock(side_effect=response);result=load_calendar([2018,2019],folder,fetcher=fetch)
            self.assertTrue(result['available']);self.assertEqual(fetch.call_count,4)
            joined=join_calendar([dict(date=date(2018,12,31)),dict(date=date(2019,11,28))],result)
            self.assertEqual(joined[0]['until_next'],1)
            self.assertEqual(joined[1]['holiday_name'],'Thanksgiving Day');self.assertEqual(joined[1]['since_previous'],0)
            # Routing is based on uploaded years rather than a hardcoded 2018/2019 pair.
            result=load_calendar([2019],folder,fetcher=fetch)
            self.assertEqual([r['year'] for r in result['statuses']],[2018,2019,2020])


class ForecastMathTests(unittest.TestCase):
    def test_mae_rmse_and_signed_wape_formulas(self):
        m=error_metrics([1,3],[2,1]);self.assertEqual(m['mae'],1.5);self.assertAlmostEqual(m['rmse'],2.5**.5);self.assertEqual(m['wape'],75)
        self.assertEqual(error_metrics([-1,1],[0,0])['wape'],100)
        self.assertIsNone(error_metrics([0,0],[1,1])['wape'])
        with self.assertRaises(ValueError):error_metrics([],[])
        with self.assertRaises(ValueError):error_metrics([1],[1,2])

    def sample(self):
        data=validated();daily={}
        for row in data.transactions:
            item=daily.setdefault(row['PURCHASE_'],dict(date=row['PURCHASE_'],units=0,spending=Decimal(0)))
            item['units']+=row['UNITS'];item['spending']+=row['SPEND']
        return join_calendar([daily[d] for d in sorted(daily)],calendar_fixture([2018,2019]))

    def test_chronological_separation_baseline_and_identical_holdout(self):
        rows=self.sample();train,test,reason=chronological_split(rows)
        self.assertIsNone(reason);self.assertEqual((len(train),len(test)),(34,34));self.assertLess(max(r['date'] for r in train),min(r['date'] for r in test))
        result=evaluate_models(rows,'units',True);mean=sum(r['units'] for r in train)/len(train)
        self.assertTrue(all(r['mean']==mean for r in result['predictions']))
        self.assertTrue(all(m['test_count']==34 for m in result['models']))
        self.assertEqual([r['date'] for r in result['predictions']],[r['date'] for r in test])
        self.assertTrue(all(all(k in r for k in ('mean','calendar','holiday')) for r in result['predictions']))

    def test_target_leakage_and_preprocessing_fit_only_on_train(self):
        rows=self.sample();result=evaluate_models(rows,'units',True)
        modified=[{**r,'units':r['units']*1000,'spending':Decimal('999999'),'records':999999} if r['date'].year==2019 else dict(r) for r in rows]
        again=evaluate_models(modified,'units',True)
        for a,b in zip(result['predictions'],again['predictions']):
            for key in ('mean','calendar','holiday'):self.assertEqual(a[key],b[key])
        self.assertNotEqual(result['models'][0]['mae'],again['models'][0]['mae'])
        self.assertEqual(list(feature_frame(rows).columns),['month','weekday','position'])
        train=[r for r in rows if r['date'].year==2018 and r['date'].month!=11]
        pipeline=ridge_pipeline(True);x=feature_frame(train,True);pipeline.fit(x,[r['units'] for r in train])
        encoder=pipeline.named_steps['preprocess'].named_transformers_['categories']
        self.assertNotIn('11',encoder.categories_[0])
        scaler=pipeline.named_steps['preprocess'].named_transformers_['numeric']
        self.assertAlmostEqual(scaler.mean_[0],x['position'].mean())
        self.assertNotIn('units',pipeline.named_steps['preprocess'].feature_names_in_)

    def test_empty_insufficient_and_zero_target(self):
        self.assertIsNotNone(evaluate_models([],'units',False)['reason'])
        self.assertIsNotNone(evaluate_models(self.sample()[:10],'units',True)['reason'])
        result=evaluate_models([{**r,'units':0} for r in self.sample()],'units',True)
        self.assertTrue(all(m['mae']==0 and m['wape'] is None for m in result['models']))
        self.assertIsNone(result['holiday_improvement'])


class ForecastDatabaseTests(unittest.TestCase):
    def setUp(self):self.engine=create_engine('sqlite://');replace_datasets(self.engine,validated())
    def tearDown(self):self.engine.dispose()

    def test_aggregation_join_missing_christmas_and_signed_values(self):
        f=build_forecasting(self.engine,{},calendar_fixture)
        self.assertEqual(f['count'],68)
        self.assertFalse(any(r['date'].month==12 and r['date'].day==25 for r in f['daily']))
        self.assertEqual(f['total_units'],sum(t['UNITS'] for t in validated().transactions))
        self.assertEqual(f['total_spending'],sum((t['SPEND'] for t in validated().transactions),Decimal(0)))
        self.assertEqual(len([r for r in f['daily'] if r['is_holiday']]),1)
        self.assertEqual(len(f['charts']),4)

    def test_filters_missing_category_dates_and_external_failure(self):
        f=build_forecasting(self.engine,{'region':'WEST','department':'NON-FOOD'},calendar_fixture)
        self.assertEqual(f['count'],2);self.assertEqual(f['total_units'],-4);self.assertIsNotNone(f['model']['reason'])
        f=build_forecasting(self.engine,{},unavailable)
        self.assertEqual([m['key'] for m in f['model']['models']],['mean','calendar'])
        self.assertEqual(f['groups'],[]);self.assertTrue(all('holiday' not in r for r in f['model']['predictions']))
        for args in ({'target':'bad'},{'region':'bad'},MultiDict([('target','units'),('target','spending')])):
            with self.subTest(args=args),self.assertRaises(FilterError):build_forecasting(self.engine,args,calendar_fixture)

    def test_date_defense_and_sql_server_compilation(self):
        _,_,_,t=retail_tables(self.engine);record={**validated().transactions[0],'BASKET_NUM':'99999','PURCHASE_':date(2019,8,24),'YEAR':2019,'UNITS':99999}
        with self.engine.begin() as c:
            c.execute(text('PRAGMA ignore_check_constraints=ON'));c.execute(t.insert(),record);c.execute(text('PRAGMA ignore_check_constraints=OFF'))
        self.assertEqual(build_forecasting(self.engine,{},calendar_fixture)['count'],68)
        class Azure: dialect=mssql.dialect()
        self.assertIn('DATEPART(day,',str(forecast_query(Azure()).compile(dialect=mssql.dialect())))

    def test_later_uploaded_years_use_latest_chronological_holdout(self):
        h,t,p=fixture_rows()
        for row in t:
            row['PURCHASE_']=str(int(row['YEAR'])+1)+row['PURCHASE_'][4:]
            row['YEAR']=row['PURCHASE_'][:4]
        replace_datasets(self.engine,validated((h,t,p)))
        f=build_forecasting(self.engine,{},unavailable)
        self.assertTrue(all(r['date'].year==2019 for r in f['model']['train']))
        self.assertTrue(all(r['date'].year==2020 for r in f['model']['test']))
        self.assertEqual((len(f['model']['train']),len(f['model']['test'])),(34,34))

    def test_empty_database(self):
        _,h,p,t=retail_tables(self.engine)
        with self.engine.begin() as c:
            for table in (t,p,h):c.execute(table.delete())
        f=build_forecasting(self.engine,{},unavailable)
        self.assertEqual(f['count'],0);self.assertEqual(f['model']['predictions'],[])


class ForecastWebTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True,RETAIL_ADMIN_USERS={'admin'})
        self.ctx=app.app_context();self.ctx.push();db.session.remove();retail_tables(db.engine)[0].drop_all(db.engine);db.drop_all();db.create_all()
        replace_datasets(db.engine,validated());self.client=csrf_client(app)
        self.client.post('/register',data={'username':'admin','email':'admin@example.com','password':'password123'})
        self.calendar=patch('src.demand_forecasting.load_calendar',side_effect=calendar_fixture);self.calendar.start()
    def tearDown(self):self.calendar.stop();db.session.remove();self.ctx.pop()

    def test_authenticated_rendering_and_secondary_target(self):
        for args in ({},{'target':'spending'},{'region':'EAST','department':'FOOD'}):
            response=self.client.get('/demand-forecasting',query_string=args)
            self.assertEqual(response.status_code,200)
            for item in (b'Chronological',b'WAPE',b'Historical holdout',b'External calendar',b'Christmas Day'):
                self.assertIn(item.lower(),response.data.lower())
            self.assertEqual(response.headers['Cache-Control'],'private, no-store')
        self.assertIn(b'Demand Forecasting',self.client.get('/').data)
        self.client.post('/logout');self.assertEqual(self.client.get('/demand-forecasting').status_code,302)

    def test_invalid_insufficient_and_safe_external_failure(self):
        self.assertEqual(self.client.get('/demand-forecasting?target=bad').status_code,400)
        self.assertIn(b'Insufficient data',self.client.get('/demand-forecasting?region=WEST').data)
        with patch('src.demand_forecasting.load_calendar',side_effect=unavailable):
            response=self.client.get('/demand-forecasting')
            self.assertEqual(response.status_code,200);self.assertIn(b'External calendar unavailable',response.data)
            self.assertIn(b'Unavailable: insufficient observations or external calendar',response.data)
        with patch('src.app.build_forecasting',side_effect=RuntimeError('Password=NEVER_EXPOSE')):
            response=self.client.get('/demand-forecasting')
            self.assertEqual(response.status_code,503);self.assertNotIn(b'NEVER_EXPOSE',response.data)

    def test_replacement_updates_daily_target_and_predictions(self):
        before=build_forecasting(db.engine,{},calendar_fixture)
        self.client.get('/upload')
        with self.client.session_transaction() as s:token=s['upload_csrf']
        h,t,p=fixture_rows()
        for r in t:r['UNITS']=str(int(r['UNITS'])*2)
        form={'csrf_token':token,'households':(io.BytesIO(serialized('households',h)),'h.csv'),'transactions':(io.BytesIO(serialized('transactions',t)),'t.csv'),'products':(io.BytesIO(serialized('products',p)),'p.csv')}
        self.assertEqual(self.client.post('/upload',data=form).status_code,302)
        after=build_forecasting(db.engine,{},calendar_fixture)
        self.assertEqual(after['total_units'],before['total_units']*2)
        self.assertAlmostEqual(after['model']['predictions'][0]['mean'],before['model']['predictions'][0]['mean']*2)
        self.assertEqual(self.client.get('/demand-forecasting').status_code,200)


@unittest.skipIf(os.environ.get("RETAIL_SKIP_ORIGINAL_DATA_TESTS") == "1", "Original assignment CSVs are unavailable in public CI; full local acceptance is required.")
class ForecastOriginalAcceptanceTests(unittest.TestCase):
    def test_original_daily_counts_and_deterministic_genuine_calendar_snapshot(self):
        source=ROOT/'The_Complete_Retail_Journey_Sample'
        data=validate_datasets(source/'400_households.csv',source/'400_transactions.csv',source/'400_products.csv')
        with tempfile.TemporaryDirectory(dir=ARTIFACTS) as folder:
            engine=create_engine('sqlite:///'+str(Path(folder)/'forecast.db'))
            try:
                replace_datasets(engine,data);f=build_forecasting(engine,{},calendar_fixture)
                self.assertEqual((f['count'],f['record_count'],f['total_units'],f['total_spending']),(68,84609,108513,Decimal('318336.86')))
                self.assertEqual((len(f['model']['train']),len(f['model']['test'])),(34,34))
                for rows,year in ((f['model']['train'],2018),(f['model']['test'],2019)):self.assertTrue(all(r['date'].year==year for r in rows))
                expected=[(390.621107266436,472.7554114610894,24.02170027322172),(340.85919895814294,421.2967583460047,20.961533722646614),(329.3506236880631,407.6644208472145,20.2538004727864)]
                for model,(mae,rmse,wape) in zip(f['model']['models'],expected):
                    self.assertAlmostEqual(model['mae'],mae,places=5);self.assertAlmostEqual(model['rmse'],rmse,places=5);self.assertAlmostEqual(model['wape'],wape,places=5)
                self.assertAlmostEqual(f['model']['holiday_improvement'],3.3763428727335296,places=5)
                self.assertEqual([g['count'] for g in f['groups']],[1,22,45])
                holiday=next(r for r in f['daily'] if r['is_holiday']);self.assertEqual((holiday['date'],holiday['units']),(date(2019,11,28),565))
                self.assertFalse(any(r['date'].month==12 and r['date'].day==25 for r in f['daily']))
                print('\nFORECAST BASELINE:',f['count'],f['total_units'],'MODELS:',f['model']['models'],'HOLIDAY MAE IMPROVEMENT:',f['model']['holiday_improvement'],flush=True)
                print('HOLIDAY GROUPS:',f['groups'],flush=True)
            finally:engine.dispose()


if __name__=='__main__':unittest.main(verbosity=2)
