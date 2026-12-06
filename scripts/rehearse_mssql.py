"""OPT-IN native rehearsal in an existing EMPTY LOCAL test database only.

Never accepts Azure hosts/engine editions or creates a database. Retains fixtures.
Not imported by ordinary tests; no automatic opt-in or production URL fallback.
"""
import argparse
import os
from pathlib import Path
import re
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from sqlalchemy import create_engine,event,select,text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool
from src.retail_data import SCHEMAS,validate_datasets
from src.retail_store import fetch_household,replace_datasets,RetailSchemaError,ensure_schema,inspect_check_constraints,define_retail_tables
from scripts.migrate_legacy_retail import migrate
from scripts.migration_support import accounts,lock_retail,physical_tables
from scripts.retail_acceptance import prepare_snapshot,restore_snapshot,verify_snapshot
from scripts.validate_migration import validate


def local_url(value):
    try:
        url=make_url(value)
        options={key.lower():val for key,val in url.query.items()}
        if url.drivername!='mssql+pyodbc' or url.host not in ('localhost','127.0.0.1','::1'):raise ValueError
        if not re.fullmatch(r'retail_migration_test_[a-zA-Z0-9_]+',url.database or ''):raise ValueError
        if set(options)-{'driver','encrypt','trustservercertificate','connection timeout'}:raise ValueError
        if any(not isinstance(v,str) for v in options.values()):raise ValueError
    except Exception:raise ValueError('Rehearsal accepts only literal loopback and retail_migration_test_* database; no DSN, tunnel or Azure target.') from None
    return url


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,required=True)
    args=parser.parse_args();engine=None
    try:
        if os.environ.get('LOCAL_MSSQL_REHEARSAL')!='1':raise ValueError('Explicit local rehearsal opt-in required.')
        url=local_url(os.environ.get('LOCAL_MSSQL_TEST_URL',''))
        import pyodbc
        pyodbc.pooling=False
        data=validate_datasets(*(args.data_dir/('400_'+name+'.csv') for name in ('households','transactions','products')))
        engine=create_engine(url,poolclass=NullPool)
        with engine.begin() as c:
            if c.scalar(text('SELECT DB_NAME()'))!=url.database:raise ValueError('Unexpected DB target.')
            if c.scalar(text("SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))")) not in (2,3,4):raise ValueError('Cloud engine refused.')
            if c.scalar(text('SELECT COUNT(*) FROM sys.tables WHERE is_ms_shipped=0')):raise ValueError('Local scratch database is not empty.')
            for name in ('households','products','transactions'):
                definitions=[]
                for column in SCHEMAS[name]:
                    kind='bigint' if column in ('HSHD_NUM','PRODUCT_NUM','BASKET_NUM','UNITS','WEEK_NUM','YEAR') else 'float' if column=='SPEND' else 'varchar(max)'
                    definitions.append('['+column+'] '+kind+' NULL')
                c.exec_driver_sql('CREATE TABLE dbo.'+name+'('+','.join(definitions)+')')
            c.exec_driver_sql('CREATE TABLE dbo.[user](id int IDENTITY(1,1) PRIMARY KEY,username varchar(80) NOT NULL UNIQUE,email varchar(254) NOT NULL UNIQUE,password_hash varchar(256) NOT NULL)')
            for i in range(1,4):
                c.execute(text('INSERT dbo.[user](username,email,password_hash) VALUES(:u,:e,:p)'),dict(u='local-fixture-'+str(i),e='fixture'+str(i)+'@example.invalid',p='local-test-fixture-never-used-for-authentication'))
            for name,rows in zip(('households','products','transactions'),(data.households,data.products,data.transactions)):
                legacy=[]
                for row in rows:
                    item=dict(row)
                    for key in ('HSHD_NUM','PRODUCT_NUM','BASKET_NUM'):
                        if key in item:item[key]=int(item[key])
                    if name=='transactions':item['PURCHASE_']=item['PURCHASE_'].strftime('%d-%b-%y');item['SPEND']=float(item['SPEND'])
                    legacy.append(item)
                columns=SCHEMAS[name]
                statement=text('INSERT dbo.'+name+'('+','.join('['+key+']' for key in columns)+') VALUES('+','.join(':'+key for key in columns)+')')
                for start in range(0,len(legacy),500):c.execute(statement,legacy[start:start+500])
        with engine.connect() as c:before=accounts(c)
        print('PASS local legacy fixture load: 400 households / 67284 products / 84609 transactions / 3 accounts',flush=True)
        # Real transactional-DDL failure, before the successful run.
        def transfer_failure(conn,cursor,statement,parameters,context,executemany):
            if statement.startswith('ALTER SCHEMA dbo TRANSFER'):raise RuntimeError('local-rehearsal-injected-transfer-failure')
        event.listen(engine,'before_cursor_execute',transfer_failure)
        try:
            try:migrate(engine,url.database,execute=True,backup_reference='local-scratch-fixture')
            except RuntimeError:pass
            else:raise AssertionError('Injected migration failure was not observed.')
        finally:event.remove(engine,'before_cursor_execute',transfer_failure)
        with engine.connect() as c:
            if c.scalar(text("SELECT SCHEMA_ID('retail_legacy_v7')")) is not None:raise AssertionError('DDL did not roll back.')
            if accounts(c)!=before:raise AssertionError('Accounts changed.')
        print('PASS injected migration failure: native DDL rolled back; original accounts retained',flush=True)
        migrate(engine,url.database,execute=True,backup_reference='local-scratch-fixture')
        with engine.connect() as c:validate(c,3,data)
        print('PASS migration and complete typed/legacy/original row equality; 3 accounts retained',flush=True)
        # Verify catalog-backed validation rejects disabled, enabled-but-untrusted
        # and absent required checks, then restore the original trusted definition.
        from sqlalchemy import inspect
        with engine.connect() as c:
            checks=inspect_check_constraints(c,inspect(c),define_retail_tables(c)[3])
            definition=next(r['sqltext'] for r in checks if r['name']=='ck_transactions_year')
        def must_reject():
            try:ensure_schema(engine)
            except RetailSchemaError:return
            raise AssertionError('Invalid required check was accepted.')
        with engine.begin() as c:c.exec_driver_sql('ALTER TABLE dbo.transactions NOCHECK CONSTRAINT ck_transactions_year')
        must_reject()
        with engine.begin() as c:c.exec_driver_sql('ALTER TABLE dbo.transactions CHECK CONSTRAINT ck_transactions_year')
        must_reject()
        with engine.begin() as c:c.exec_driver_sql('ALTER TABLE dbo.transactions WITH CHECK CHECK CONSTRAINT ck_transactions_year')
        ensure_schema(engine)
        with engine.begin() as c:c.exec_driver_sql('ALTER TABLE dbo.transactions DROP CONSTRAINT ck_transactions_year')
        must_reject()
        with engine.begin() as c:c.exec_driver_sql('ALTER TABLE dbo.transactions WITH CHECK ADD CONSTRAINT ck_transactions_year CHECK '+definition)
        ensure_schema(engine)
        print('PASS native required-check rejection: disabled, untrusted and missing; trusted repair validated',flush=True)
        if len(fetch_household(engine,10))!=137:raise AssertionError('Household result differs.')
        with engine.begin() as c:lock_retail(c);manifest=prepare_snapshot(c,data)
        replace_datasets(engine,data)
        with engine.connect() as c:verify_snapshot(c,manifest,data)
        print('PASS native snapshot and idempotent CSV replacement; exact rows and all accounts unchanged',flush=True)
        # Change a typed value locally, then prove rollback of failed recovery and
        # successful exact restore. These fixtures never reside in production.
        t=physical_tables(engine)[2]
        with engine.begin() as c:c.execute(t.update().where(t.c.HSHD_NUM=='0010').values(SPEND=t.c.SPEND+1))
        def recovery_failure(conn,cursor,statement,parameters,context,executemany):
            if statement.startswith('INSERT INTO dbo.products'):raise RuntimeError('local-rehearsal-injected-recovery-failure')
        event.listen(engine,'before_cursor_execute',recovery_failure)
        try:
            try:
                with engine.begin() as c:lock_retail(c);restore_snapshot(c,manifest)
            except RuntimeError:pass
            else:raise AssertionError('Recovery injection was not observed.')
        finally:event.remove(engine,'before_cursor_execute',recovery_failure)
        with engine.connect() as c:
            if c.scalar(select(t.c.SPEND).where(t.c.HSHD_NUM=='0010').limit(1)) is None:raise AssertionError('Failed recovery lost data.')
        with engine.begin() as c:lock_retail(c);restore_snapshot(c,manifest)
        with engine.connect() as c:verify_snapshot(c,manifest,data)
        print('PASS injected recovery rollback and exact typed restore; all accounts retained',flush=True)
        rollback=(ROOT/'scripts/sql/rollback_retail.sql').read_text()
        rollback=rollback.replace("DB_NAME()<>'user-db'","DB_NAME()<>'"+url.database+"'").replace('@Approved bit=0','@Approved bit=1').replace('@ConfirmedNoUnreconciledWrites bit=0','@ConfirmedNoUnreconciledWrites bit=1')
        with engine.begin() as c:c.exec_driver_sql(rollback)
        with engine.connect() as c:
            if accounts(c)!=before:raise AssertionError('Rollback changed accounts.')
        try:replace_datasets(engine,data)
        except RetailSchemaError:pass
        else:raise AssertionError('Restored legacy schema should reject replacement.')
        print('PASS native local migration failure/rollback, full migration, exact original-data equality, three-account preservation, replacement, typed recovery and schema rollback. Fixtures retained.')
    except Exception as exc:parser.exit(1,'Local MSSQL rehearsal stopped ('+type(exc).__name__+'). No secrets printed. Inspect only the explicitly designated local scratch database.\n')
    finally:
        if engine is not None:engine.dispose()


if __name__=='__main__':main()
