"""Operator migration. Default is read-only; three accounts expected, none rewritten.

Standalone bundle: no app import, Redis or application SECRET_KEY requirement.
"""
import argparse
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import MetaData, inspect, text
from src.legacy_migration import normalize_legacy_rows
from src.retail_store import define_retail_tables, ensure_schema
from scripts.migration_support import (accounts,assert_baseline,assert_rows,assert_target,
    insert_rows,lock_retail,operator_engine,write_authorization)

STAGE='retail_v7_stage'
BACKUP='retail_legacy_v7'


def stage_tables(bind):
    _,*tables=define_retail_tables(bind)  # Never use the MSSQL read-only projection.
    metadata=MetaData()
    return metadata,[table.to_metadata(metadata,schema=STAGE,referred_schema_fn=lambda *args:STAGE) for table in tables]


def check_dependencies(connection):
    ids="OBJECT_ID('dbo.households'),OBJECT_ID('dbo.products'),OBJECT_ID('dbo.transactions')"
    statements=[
        "SELECT COUNT(*) FROM sys.indexes WHERE object_id IN ("+ids+") AND index_id>0",
        "SELECT COUNT(*) FROM sys.objects WHERE parent_object_id IN ("+ids+") AND type IN ('C','D','F','PK','UQ')",
        "SELECT COUNT(*) FROM sys.computed_columns WHERE object_id IN ("+ids+")",
        "SELECT COUNT(*) FROM sys.sql_expression_dependencies WHERE (referenced_id IN ("+ids+") OR (referenced_entity_name IN ('households','products','transactions') AND referenced_schema_name='dbo' AND (referenced_database_name IS NULL OR referenced_database_name=DB_NAME()))) AND referencing_id NOT IN ("+ids+")",
        "SELECT COUNT(*) FROM sys.foreign_keys WHERE referenced_object_id IN ("+ids+") AND parent_object_id NOT IN ("+ids+")",
        "SELECT COUNT(*) FROM sys.triggers WHERE parent_id IN ("+ids+")",
        "SELECT COUNT(*) FROM sys.synonyms WHERE PARSENAME(base_object_name,1) IN ('households','products','transactions') AND PARSENAME(base_object_name,2)='dbo'",
    ]
    if any(connection.scalar(text(query)) for query in statements):
        raise ValueError('Retail metadata/dependencies/triggers/synonyms require a separate reviewed plan.')
    if connection.scalar(text("SELECT COUNT(*) FROM sys.schemas WHERE name IN ('retail_v7_stage','retail_legacy_v7','retail_failed_v7','retail_upload_before_v7')")):
        raise ValueError('Migration/acceptance schemas already exist; refuse overwrite or rerun.')
    if connection.scalar(text("SELECT COLUMNPROPERTY(OBJECT_ID('dbo.[user]'),'id','IsIdentity')"))!=1:
        raise ValueError('Existing user ID identity configuration requires review; no authentication DDL permitted.')


def migrate(engine,expected_database,expected_users=3,execute=False,backup_reference=None,acknowledge_existing=False):
    if engine.dialect.name!='mssql':raise ValueError('Migration supports MSSQL only.')
    if execute:write_authorization(expected_database,backup_reference,acknowledge_existing)
    # Resolve the physical API before connecting or issuing any DDL.
    staged,tables=stage_tables(engine)
    with engine.begin() as connection:
        assert_target(connection,expected_database)
        if connection.scalar(text("SELECT HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','VIEW DEFINITION')"))!=1:
            raise ValueError('Database metadata visibility is required for complete dependency review.')
        if execute:lock_retail(connection)
        before=accounts(connection,expected_users,lock=execute)
        check_dependencies(connection)
        rows={}
        for name in ('households','products','transactions'):
            suffix=' WITH (TABLOCKX,HOLDLOCK)' if execute else ''
            rows[name]=connection.execute(text('SELECT * FROM dbo.'+name+suffix)).mappings().all()
        data=normalize_legacy_rows(rows['households'],rows['transactions'],rows['products'])
        assert_baseline(data)
        if not execute:
            return dict(mode='read-only',households=400,products=67284,transactions=84609,users=len(before),dependencies='checked')
        connection.execute(text('CREATE SCHEMA '+STAGE+' AUTHORIZATION dbo'))
        connection.execute(text('CREATE SCHEMA '+BACKUP+' AUTHORIZATION dbo'))
        staged.create_all(connection)
        insert_rows(connection,tables,data)
        assert_rows(connection,tables,data)
        for name in ('transactions','products','households'):
            connection.execute(text('ALTER SCHEMA '+BACKUP+' TRANSFER dbo.'+name))
        for name in ('households','products','transactions'):
            connection.execute(text('ALTER SCHEMA dbo TRANSFER '+STAGE+'.'+name))
        if accounts(connection,expected_users)!=before:
            raise ValueError('Authentication snapshot changed; migration aborted.')
        ensure_schema(connection)
        from scripts.migration_support import physical_tables
        assert_rows(connection,physical_tables(connection),data)
        result=dict(mode='migrated',households=400,products=67284,transactions=84609,users=len(before),legacy_schema=BACKUP)
    return result  # Success is reported only after transaction commit.


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-database',required=True)
    parser.add_argument('--expected-users',type=int,default=3)
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--acknowledge-existing-database-cutover',action='store_true')
    parser.add_argument('--backup-reference')
    args=parser.parse_args();engine=None
    try:
        engine=operator_engine()
        print(migrate(engine,args.expected_database,args.expected_users,args.execute,args.backup_reference,args.acknowledge_existing_database_cutover))
    except Exception as exc:
        parser.exit(1,'Migration stopped ('+type(exc).__name__+'). No secrets printed. If connectivity was lost during commit, inspect database state before retrying; do not assume rollback.\n')
    finally:
        if engine is not None:engine.dispose()


if __name__=='__main__':main()
