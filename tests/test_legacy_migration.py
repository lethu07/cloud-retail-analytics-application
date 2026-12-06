"""Strict legacy normalization and physical MSSQL staging regressions."""
from security_client import ensure_isolated
from src.app import app
ensure_isolated(app)
import unittest
from unittest.mock import MagicMock
from decimal import Decimal
from sqlalchemy import MetaData,create_engine
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable
from src.legacy_migration import normalize_legacy_rows
from src.retail_store import define_retail_tables,replace_datasets,fetch_household,ensure_schema,RetailSchemaError
from test_retail import fixture_rows


class LegacyMigrationTests(unittest.TestCase):
    def test_native_ids_float_noise_dates_unknowns_and_signed_values(self):
        h,t,p=fixture_rows();t[1]['SPEND']=3.5000000000000004
        h[0]['HSHD_NUM']=10
        data=normalize_legacy_rows(h,t,p)
        self.assertEqual(data.transactions[1]['SPEND'],Decimal('3.50'))
        self.assertEqual(data.households[0]['HSHD_NUM'],'0010')
        self.assertIsNone(data.households[0]['INCOME_RANGE'])
        self.assertEqual(data.transactions[0]['SPEND'],Decimal('-1.25'))
        engine=create_engine('sqlite://')
        replace_datasets(engine,data)
        self.assertEqual(len(fetch_household(engine,10)),3)
        engine.dispose()

    def test_no_excluded_dates_subcent_values_or_duplicates_can_be_silently_removed(self):
        for kind in ['date','subcent','duplicate','orphan','year','null','extra']:
            h,t,p=fixture_rows()
            if kind=='date':t[0]['PURCHASE_']='24-AUG-19'
            elif kind=='subcent':t[0]['SPEND']=1.234
            elif kind=='duplicate':t.append(t[0].copy())
            elif kind=='orphan':t[0]['HSHD_NUM']=9999
            elif kind=='year':t[0]['YEAR']=2018
            elif kind=='extra':h[0]['UNEXPECTED']='unreviewed source field'
            else:t[0]['SPEND']=None
            with self.subTest(kind=kind),self.assertRaises(ValueError):normalize_legacy_rows(h,t,p)

    def test_legacy_schema_still_refused_by_replacement_guard(self):
        engine=create_engine('sqlite://')
        with engine.begin() as connection:
            connection.exec_driver_sql('CREATE TABLE households (HSHD_NUM BIGINT, L TEXT)')
        with self.assertRaises(RetailSchemaError):ensure_schema(engine)
        engine.dispose()

    def test_staging_metadata_foreign_keys_and_constraints_compile_for_mssql(self):
        engine=MagicMock();engine.dialect=mssql.dialect();engine.dialect.server_version_info=(16,0)
        _,*tables=define_retail_tables(engine);meta=MetaData()
        copies=[table.to_metadata(meta,schema='retail_v7_stage',referred_schema_fn=lambda *args:'retail_v7_stage') for table in tables]
        sql='\n'.join(str(CreateTable(table).compile(dialect=engine.dialect)) for table in copies)
        self.assertIn('retail_v7_stage.households',sql)
        self.assertIn('REFERENCES retail_v7_stage.products',sql)
        self.assertIn('NUMERIC(14, 2)',sql)
        self.assertIn('ck_transactions_required_dates',sql)
