"""MSSQL catalog reflection; ordinary tests never connect to a SQL server."""
from security_client import ensure_isolated
from src.app import app
ensure_isolated(app)
import unittest
from unittest.mock import MagicMock,patch
from sqlalchemy import MetaData
from sqlalchemy.dialects import mssql,sqlite
from sqlalchemy.engine import Connection,Engine
from src.retail_store import (define_retail_tables,ensure_schema,inspect_check_constraints,RetailSchemaError)

NAMES=['ck_transactions_required_dates','ck_transactions_year','ck_transactions_week']
def rows():return [dict(name=name,sqltext='fixture-definition-'+name,is_disabled=False,is_not_trusted=False) for name in NAMES]


class CatalogInspectionTests(unittest.TestCase):
    def connection(self):
        connection=MagicMock(spec=Connection);connection.dialect=mssql.dialect()
        connection.execute.return_value.mappings.return_value.__iter__.side_effect=lambda:iter(rows())
        return connection

    def test_mssql_connection_reused_and_default_inspector_never_called(self):
        connection=self.connection();inspector=MagicMock()
        inspector.get_check_constraints.side_effect=NotImplementedError
        table=define_retail_tables(connection)[3]
        actual=inspect_check_constraints(connection,inspector,table)
        self.assertEqual(actual,rows());inspector.get_check_constraints.assert_not_called()
        statement,parameters=connection.execute.call_args.args
        for fragment in ['sys.check_constraints','sys.tables','sys.schemas','is_disabled','is_not_trusted','definition AS sqltext']:
            self.assertIn(fragment,str(statement))
        self.assertEqual(parameters,{'schema_name':'dbo','table_name':'transactions'})
        self.assertNotIn('dbo.transactions',str(statement))  # names are bound parameters

    def test_mssql_engine_opens_a_scoped_connection(self):
        engine=MagicMock(spec=Engine);engine.dialect=mssql.dialect()
        connection=self.connection();engine.connect.return_value.__enter__.return_value=connection
        table=define_retail_tables(engine)[3]
        self.assertEqual(inspect_check_constraints(engine,MagicMock(),table),rows())
        engine.connect.assert_called_once();engine.connect.return_value.__exit__.assert_called_once()

    def test_custom_schema_is_bound_without_sql_interpolation(self):
        connection=self.connection();table=define_retail_tables(connection)[3]
        staged=table.to_metadata(MetaData(),schema='retail_v7_stage',referred_schema_fn=lambda *args:'retail_v7_stage')
        inspect_check_constraints(connection,MagicMock(),staged)
        self.assertEqual(connection.execute.call_args.args[1]['schema_name'],'retail_v7_stage')

    def test_sqlite_uses_existing_inspector_behavior(self):
        engine=MagicMock();engine.dialect=sqlite.dialect();inspector=MagicMock()
        expected=[dict(name='fixture',sqltext='UNITS >= -10')];inspector.get_check_constraints.return_value=expected
        table=define_retail_tables(engine)[3]
        self.assertIs(inspect_check_constraints(engine,inspector,table),expected)
        inspector.get_check_constraints.assert_called_once_with('transactions',schema=None)
        engine.connect.assert_not_called()

    def schema_fixture(self,constraints):
        engine=MagicMock(spec=Engine);engine.dialect=mssql.dialect()
        _,*tables=define_retail_tables(engine);by_name={t.name:t for t in tables}
        inspector=MagicMock();inspector.has_table.return_value=True
        inspector.get_columns.side_effect=lambda name,schema=None:[{'name':c.name,'type':c.type,'nullable':c.nullable} for c in by_name[name].c]
        inspector.get_pk_constraint.side_effect=lambda name,schema=None:{'constrained_columns':[c.name for c in by_name[name].primary_key]}
        inspector.get_foreign_keys.return_value=[{'constrained_columns':['HSHD_NUM']},{'constrained_columns':['PRODUCT_NUM']}]
        inspector.get_check_constraints.side_effect=NotImplementedError
        connection=self.connection();connection.execute.return_value.mappings.return_value.__iter__.side_effect=lambda:iter(constraints)
        engine.connect.return_value.__enter__.return_value=connection
        return engine,inspector,connection

    def test_enabled_trusted_required_checks_allow_schema_validation(self):
        engine,inspector,_=self.schema_fixture(rows())
        with patch('src.retail_store.inspect',return_value=inspector),patch.object(MetaData,'create_all') as create:
            ensure_schema(engine);create.assert_called_once()
        inspector.get_check_constraints.assert_not_called()

    def test_missing_disabled_or_untrusted_checks_are_never_accepted(self):
        variants=[rows()[:-1],rows(),rows()]
        variants[1][0]['is_disabled']=True;variants[2][1]['is_not_trusted']=True
        for constraints in variants:
            engine,inspector,_=self.schema_fixture(constraints)
            with self.subTest(constraints=[r['name'] for r in constraints]),patch('src.retail_store.inspect',return_value=inspector),patch.object(MetaData,'create_all') as create,self.assertRaises(RetailSchemaError):
                ensure_schema(engine)
            create.assert_not_called()

    def test_catalog_permission_error_is_not_suppressed(self):
        engine,inspector,connection=self.schema_fixture(rows())
        connection.execute.side_effect=RuntimeError('fixture-catalog-denied')
        with patch('src.retail_store.inspect',return_value=inspector),patch.object(MetaData,'create_all') as create,self.assertRaises(RuntimeError):
            ensure_schema(engine)
        create.assert_not_called()
