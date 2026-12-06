"""Isolated operator regressions. No live MSSQL/Azure connections."""
from security_client import ensure_isolated
from src.app import app
ensure_isolated(app)
from contextlib import contextmanager,redirect_stderr
import io
from pathlib import Path
from unittest.mock import MagicMock, patch
import json
import os
import subprocess
import sys
import tempfile
import unittest
from sqlalchemy import Column,Integer,MetaData,String,Table,create_engine,event,inspect,select,text
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable
from scripts.migrate_legacy_retail import migrate,stage_tables
from scripts.migration_support import (account_digest,accounts,assert_baseline,backup_tables,
    data_digests,lock_retail,physical_tables,read_typed,validate_url)
from scripts.rehearse_mssql import local_url
from scripts.retail_acceptance import main as acceptance_main
from scripts.retail_acceptance import (check_originals,prepare_snapshot,private_manifest,
    restore_snapshot,verify_snapshot)
from src.retail_store import replace_datasets,retail_tables
from test_retail import fixture_rows,validate_fixture

ROOT=Path(__file__).resolve().parents[1]
USERS=[(i,'operator-test-'+str(i),'test'+str(i)+'@example.invalid','fixture-private-hash-'+str(i)) for i in range(1,4)]


class PhysicalMigrationTests(unittest.TestCase):
    def fake(self,user_count=3,identity=1,dependency=0,fail_transfer=False,change_account=False):
        engine=MagicMock();engine.dialect=mssql.dialect();engine.dialect.server_version_info=(16,0)
        connection=engine.begin.return_value.__enter__.return_value;connection.dialect=engine.dialect
        raw=fixture_rows();data=validate_fixture();calls=[];user_reads=[]
        def scalar(statement,*args):
            value=str(statement)
            if 'DB_NAME()' in value and value.strip()=='SELECT DB_NAME()':return 'user-db'
            if 'HAS_PERMS_BY_NAME' in value:return 1
            if 'COLUMNPROPERTY' in value:return identity
            if 'sys.schemas' in value:return 0
            return dependency
        def execute(statement,*args):
            value=str(statement);calls.append(value);result=MagicMock()
            if 'SELECT id,username,email,password_hash' in value:
                rows=list(USERS[:user_count]);user_reads.append(1)
                if user_count==4:rows.append((4,'fourth','fourth@example.invalid','fixture-fourth'))
                if change_account and len(user_reads)>1:rows[-1]=(*rows[-1][:-1],'changed-fixture-hash')
                result.__iter__.return_value=iter(rows)
            elif value.startswith('SELECT * FROM dbo.'):
                name=value.split('dbo.')[1].split()[0]
                result.mappings.return_value.all.return_value=raw[{'households':0,'transactions':1,'products':2}[name]]
            elif statement.__class__.__name__=='Select':
                table=statement.get_final_froms()[0]
                result.mappings.return_value.all.return_value=getattr(data,table.name)
            if fail_transfer and value.startswith('ALTER SCHEMA dbo TRANSFER'):raise RuntimeError('injected-transfer-error')
            return result
        connection.scalar.side_effect=scalar;connection.execute.side_effect=execute
        return engine,connection,calls

    def test_physical_api_avoids_read_projection_and_compiles_fk_staging(self):
        engine,_,_=self.fake()
        self.assertFalse(hasattr(retail_tables(engine)[3],'to_metadata'))
        metadata,tables=stage_tables(engine)
        self.assertTrue(all(isinstance(t,Table) for t in tables))
        sql='\n'.join(str(CreateTable(t).compile(dialect=engine.dialect)) for t in tables)
        self.assertIn('REFERENCES retail_v7_stage.products',sql)
        self.assertNotIn('TRY_CONVERT',sql.upper())

    def test_standalone_import_needs_no_app_redis_or_session_secret(self):
        environment={**os.environ,'SECRET_KEY':'','LOGIN_RATE_LIMIT_STORAGE_URI':'invalid://'}
        code="import sys; from scripts.migrate_legacy_retail import stage_tables; assert 'src.app' not in sys.modules; assert 'src.configuration' not in sys.modules"
        result=subprocess.run([sys.executable,'-B','-c',code],cwd=ROOT,env=environment,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,'Operator import must not initialize the application or its backend.')

    def test_readonly_default_checks_three_accounts_without_ddl(self):
        engine,connection,calls=self.fake()
        with patch('scripts.migrate_legacy_retail.assert_baseline'):
            result=migrate(engine,'user-db')
        self.assertEqual(result['users'],3)
        self.assertFalse(any(s.startswith(('CREATE','ALTER','DELETE','INSERT')) for s in calls))
        self.assertFalse(any('sp_getapplock' in s for s in calls))

    def test_execution_preserves_full_three_account_snapshot(self):
        engine,connection,calls=self.fake()
        with patch('scripts.migrate_legacy_retail.assert_baseline'),patch.object(MetaData,'create_all'),patch('scripts.migrate_legacy_retail.ensure_schema'):
            result=migrate(engine,'user-db',execute=True,backup_reference='reviewed-fixture-backup',acknowledge_existing=True)
        self.assertEqual(result['users'],3)
        self.assertTrue(any(s.startswith('ALTER SCHEMA retail_legacy_v7') for s in calls))
        self.assertFalse(any('INSERT INTO dbo.[user]' in s or 'DELETE FROM dbo.[user]' in s for s in calls))
        self.assertIsNone(engine.begin.return_value.__exit__.call_args.args[0])

    def test_account_count_identity_and_dependency_changes_stop_before_ddl(self):
        for options in ({'user_count':2},{'user_count':4},{'identity':0},{'dependency':1}):
            engine,connection,calls=self.fake(**options)
            with self.subTest(options=options),self.assertRaises(ValueError):
                migrate(engine,'user-db',execute=True,backup_reference='fixture',acknowledge_existing=True)
            self.assertFalse(any(s.startswith(('CREATE','ALTER')) for s in calls))

    def test_transfer_failure_exits_transaction_with_error(self):
        engine,connection,calls=self.fake(fail_transfer=True)
        with patch('scripts.migrate_legacy_retail.assert_baseline'),patch.object(MetaData,'create_all'),self.assertRaises(RuntimeError):
            migrate(engine,'user-db',execute=True,backup_reference='fixture',acknowledge_existing=True)
        self.assertIs(engine.begin.return_value.__exit__.call_args.args[0],RuntimeError)

    def test_changed_third_account_aborts_before_commit(self):
        engine,connection,calls=self.fake(change_account=True)
        with patch('scripts.migrate_legacy_retail.assert_baseline'),patch.object(MetaData,'create_all'),self.assertRaises(ValueError):
            migrate(engine,'user-db',execute=True,backup_reference='fixture',acknowledge_existing=True)
        self.assertIs(engine.begin.return_value.__exit__.call_args.args[0],ValueError)

    def test_missing_backup_or_existing_database_acknowledgement_fails_before_connection(self):
        for options in ({},{'backup_reference':'fixture'}):
            engine,_,_=self.fake()
            with self.assertRaises(ValueError):migrate(engine,'user-db',execute=True,**options)
            engine.begin.assert_not_called()

    def test_native_rehearsal_refuses_cloud_non_scratch_and_connection_overrides(self):
        for value in [
            'mssql+pyodbc://u:fixture@retail-analytics-sql-server.database.windows.net/user-db',
            'mssql+pyodbc://u:fixture@localhost/user-db',
            'mssql+pyodbc://u:fixture@localhost/retail_migration_test_ok?odbc_connect=override',
        ]:
            with self.assertRaises(ValueError):local_url(value)
        self.assertEqual(local_url('mssql+pyodbc://u:fixture@127.0.0.1/retail_migration_test_ok').database,'retail_migration_test_ok')

    def test_standalone_url_refuses_fallback_overrides_and_sanitizes_errors(self):
        for url in ['mssql+pyodbc://u:fixture@server/db?driver=ODBC+Driver+18+for+SQL+Server&Encrypt=no&encrypt=yes&TrustServerCertificate=no', '', 'sqlite:///users.db','mssql+pyodbc://u:DO_NOT_PRINT@server/db?Encrypt=no',
                    'mssql+pyodbc://u:DO_NOT_PRINT@server/db?driver=ODBC+Driver+18+for+SQL+Server&Encrypt=yes&TrustServerCertificate=no&odbc_connect=override']:
            with self.assertRaises(ValueError) as caught:validate_url(url)
            self.assertNotIn('DO_NOT_PRINT',str(caught.exception))
        url=validate_url('mssql+pyodbc://u:fixture@example.invalid/user-db?driver=ODBC+Driver+18+for+SQL+Server&Encrypt=yes&TrustServerCertificate=no')
        self.assertEqual(url.database,'user-db')


class AcceptanceRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://');self.addCleanup(self.engine.dispose)
        self.data=validate_fixture();replace_datasets(self.engine,self.data)
        meta=MetaData();self.user=Table('user',meta,Column('id',Integer,primary_key=True),
            Column('username',String(80)),Column('email',String(254)),Column('password_hash',String(256)))
        meta.create_all(self.engine)
        with self.engine.begin() as c:c.execute(self.user.insert(),[dict(zip(['id','username','email','password_hash'],row)) for row in USERS])
        self.patch=patch('scripts.retail_acceptance.assert_baseline');self.patch.start();self.addCleanup(self.patch.stop)

    def snapshot(self):
        with self.engine.begin() as c:
            lock_retail(c)
            return prepare_snapshot(c,self.data)

    def test_snapshot_verify_and_idempotent_replacement_preserve_all_three_users(self):
        manifest=self.snapshot();replace_datasets(self.engine,self.data)
        with self.engine.connect() as c:
            result=verify_snapshot(c,manifest,self.data)
            self.assertEqual(accounts(c),USERS)
        self.assertEqual(result['users'],3)
        self.assertEqual(result['transactions'],3)

    def test_same_aggregate_different_rows_is_rejected_before_snapshot(self):
        t=physical_tables(self.engine)[2]
        with self.engine.begin() as c:
            c.execute(t.update().where(t.c.BASKET_NUM=='00000010').values(SPEND='3.50'))
            c.execute(t.update().where(t.c.PRODUCT_NUM=='00000010').values(SPEND='-1.25'))
        with self.engine.begin() as c,self.assertRaises(ValueError):prepare_snapshot(c,self.data)
        self.assertFalse(any(name.startswith('retail_upload') for name in inspect(self.engine).get_table_names()))

    def test_recovery_restores_every_typed_value_without_user_dml(self):
        manifest=self.snapshot();t=physical_tables(self.engine)[2]
        with self.engine.begin() as c:c.execute(t.update().values(SPEND=t.c.SPEND+1))
        with self.engine.connect() as c,self.assertRaises(ValueError):verify_snapshot(c,manifest)
        with self.engine.begin() as c:
            lock_retail(c);result=restore_snapshot(c,manifest)
        with self.engine.connect() as c:
            verify_snapshot(c,manifest,self.data);self.assertEqual(accounts(c),USERS)
        self.assertEqual(result['status'],'restored-exact-typed-data')

    def test_recovery_failure_rolls_back_deletes_and_keeps_snapshot(self):
        manifest=self.snapshot();t=physical_tables(self.engine)[2]
        with self.engine.begin() as c:c.execute(t.update().values(SPEND=t.c.SPEND+1))
        with self.engine.connect() as c:before=data_digests(read_typed(c,physical_tables(c)))
        def fail(connection,cursor,statement,parameters,context,executemany):
            if statement.startswith('INSERT INTO products'):raise RuntimeError('injected-recovery-failure')
        event.listen(self.engine,'before_cursor_execute',fail)
        try:
            with self.assertRaises(RuntimeError),self.engine.begin() as c:
                lock_retail(c);restore_snapshot(c,manifest)
        finally:event.remove(self.engine,'before_cursor_execute',fail)
        with self.engine.connect() as c:
            self.assertEqual(data_digests(read_typed(c,physical_tables(c))),before)
            self.assertEqual(accounts(c),USERS)
            self.assertEqual(data_digests(read_typed(c,backup_tables(c))),manifest['retail_sha256'])

    def test_new_fourth_account_blocks_recovery_without_deleting_any_account(self):
        manifest=self.snapshot()
        with self.engine.begin() as c:c.execute(self.user.insert(),dict(id=4,username='new',email='new@example.invalid',password_hash='fixture-only-fourth'))
        with self.engine.begin() as c,self.assertRaises(ValueError):restore_snapshot(c,manifest)
        with self.engine.connect() as c:self.assertEqual(len(c.execute(select(self.user)).all()),4)

    def test_corrupted_snapshot_is_rejected(self):
        manifest=self.snapshot();t=backup_tables(self.engine)[2]
        with self.engine.begin() as c:c.execute(t.update().values(SPEND=0))
        with self.engine.begin() as c,self.assertRaises(ValueError):restore_snapshot(c,manifest)

    def test_snapshot_cannot_be_overwritten_and_manifest_is_private(self):
        manifest=self.snapshot()
        with self.engine.begin() as c,self.assertRaises(ValueError):prepare_snapshot(c,self.data)
        with tempfile.TemporaryDirectory(dir=ROOT/'.test-artifacts') as folder:
            path=Path(folder)/'private.json';private_manifest(path,manifest)
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            contents=path.read_text()
            for row in USERS:self.assertNotIn(row[-1],contents)
            with self.assertRaises(FileExistsError):private_manifest(path,manifest)
            self.assertEqual(json.loads(contents),manifest)
            # A private recovery manifest cannot be applied on another server,
            # even when it has the same database name. Refuse before connect.
            target=dict(manifest,database='user-db',server='expected.example.invalid')
            target_path=Path(folder)/'target.json';private_manifest(target_path,target)
            engine=MagicMock();engine.url.host='wrong.example.invalid'
            arguments=['retail_acceptance.py','verify','--expected-database','user-db','--manifest',str(target_path)]
            with patch.object(sys,'argv',arguments),patch('scripts.retail_acceptance.operator_engine',return_value=engine),patch('scripts.retail_acceptance.validate_datasets',return_value=self.data),redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                acceptance_main()
            engine.begin.assert_not_called()


    def test_full_baseline_enforcer_rejects_small_test_fixture(self):
        with self.assertRaises(ValueError):assert_baseline(self.data)
