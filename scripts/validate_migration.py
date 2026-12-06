"""Read-only full-row validation of typed dbo versus retained legacy and originals."""
import argparse
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from sqlalchemy import text
from src.legacy_migration import normalize_legacy_rows
from src.retail_data import validate_datasets
from scripts.migration_support import (BACKUP,TABLE_NAMES,accounts,assert_baseline,assert_rows,
    assert_target,assert_typed_exists,operator_engine,physical_tables)


def validate(connection,expected_users=3,originals=None):
    assert_typed_exists(connection)
    users=accounts(connection,expected_users)
    raw={name:connection.execute(text('SELECT * FROM '+BACKUP+'.'+name)).mappings().all() for name in TABLE_NAMES}
    data=normalize_legacy_rows(raw['households'],raw['transactions'],raw['products'])
    assert_baseline(data);assert_rows(connection,physical_tables(connection),data)
    if originals is not None:
        assert_baseline(originals);assert_rows(connection,physical_tables(connection),originals)
    if connection.scalar(text("SELECT COUNT(*) FROM sys.check_constraints WHERE parent_object_id IN (OBJECT_ID('dbo.households'),OBJECT_ID('dbo.products'),OBJECT_ID('dbo.transactions')) AND (is_disabled=1 OR is_not_trusted=1)")):
        raise ValueError('Disabled/untrusted check constraints.')
    if connection.scalar(text("SELECT COUNT(*) FROM sys.foreign_keys WHERE parent_object_id=OBJECT_ID('dbo.transactions') AND (is_disabled=1 OR is_not_trusted=1)")):
        raise ValueError('Disabled/untrusted foreign keys.')
    if accounts(connection,expected_users)!=users:raise ValueError('Accounts changed during validation.')
    return dict(status='full-row-equality-verified',users=len(users),transactions=len(data.transactions),originals_compared=originals is not None)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-database',required=True)
    parser.add_argument('--expected-users',type=int,default=3)
    parser.add_argument('--data-dir',type=Path)
    args=parser.parse_args();engine=None
    try:
        data=None
        if args.data_dir:data=validate_datasets(*(args.data_dir/('400_'+name+'.csv') for name in ('households','transactions','products')))
        engine=operator_engine()
        with engine.connect() as connection:
            assert_target(connection,args.expected_database)
            result=validate(connection,args.expected_users,data)
        print(result)
    except Exception as exc:parser.exit(1,'Validation stopped ('+type(exc).__name__+'). No row values or secrets printed.\n')
    finally:
        if engine is not None:engine.dispose()


if __name__=='__main__':main()
