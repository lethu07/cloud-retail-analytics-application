"""Operator check/snapshot/verify/restore for an idempotent three-file upload.

No app import. Default check is read-only. User rows are never inserted/deleted.
"""
import argparse
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from sqlalchemy import delete, inspect, select, text
from src.retail_data import validate_datasets
from scripts.migration_support import (UPLOAD,TABLE_NAMES,accounts,account_digest,assert_baseline,assert_rows,
    assert_target,assert_typed_exists,backup_tables,data_digests,data_rows,insert_rows,lock_retail,
    operator_engine,physical_tables,read_typed,write_authorization)


def check_originals(connection,data,expected_users=3):
    assert_typed_exists(connection)
    assert_baseline(data)
    before=accounts(connection,expected_users)
    assert_rows(connection,physical_tables(connection),data)
    return before


def prepare_snapshot(connection,data,expected_users=3):
    before=check_originals(connection,data,expected_users)
    if accounts(connection,expected_users,lock=True)!=before:raise ValueError("Accounts changed during preparation.")
    backups=backup_tables(connection)
    inspector=inspect(connection)
    if connection.dialect.name=='mssql':
        if connection.scalar(text('SELECT SCHEMA_ID(:schema)'),{'schema':UPLOAD}) is not None:
            raise ValueError('Acceptance schema exists; never overwrite a recovery snapshot.')
        connection.execute(text('CREATE SCHEMA '+UPLOAD+' AUTHORIZATION dbo'))
    elif any(inspector.has_table(table.name) for table in backups):
        raise ValueError('Acceptance snapshot exists; refuse overwrite.')
    backups[0].metadata.create_all(connection)
    for source,destination in zip(physical_tables(connection),backups):
        connection.execute(destination.insert().from_select([c.name for c in source.c],select(source)))
    assert_rows(connection,backups,data)
    if accounts(connection,expected_users)!=before:raise ValueError('Account snapshot changed.')
    return dict(version=1,snapshot_schema=UPLOAD,expected_users=expected_users,
                account_sha256=account_digest(before),retail_sha256=data_digests(data),
                created_utc=datetime.now(timezone.utc).isoformat())


def check_manifest(manifest):
    if (manifest.get('version')!=1 or manifest.get('snapshot_schema')!=UPLOAD or
        set(manifest.get('retail_sha256',{}))!=set(TABLE_NAMES) or manifest.get('expected_users',0)<1):
        raise ValueError('Manifest format is invalid.')


def snapshot_data(connection,manifest):
    check_manifest(manifest)
    backups=backup_tables(connection)
    for table in backups:
        if not inspect(connection).has_table(table.name,schema=table.schema):
            raise ValueError('Recovery snapshot missing; refuse to synthesize or overwrite it.')
    data=read_typed(connection,backups)
    if data_digests(data)!=manifest['retail_sha256']:raise ValueError('Recovery snapshot contents changed.')
    if account_digest(accounts(connection,manifest['expected_users']))!=manifest['account_sha256']:
        raise ValueError('Accounts changed; stop for review, never overwrite users.')
    return data


def verify_snapshot(connection,manifest,originals=None):
    data=snapshot_data(connection,manifest)
    assert_typed_exists(connection)
    assert_rows(connection,physical_tables(connection),data)
    if originals is not None:assert_rows(connection,physical_tables(connection),originals)
    return dict(status='verified',users=manifest['expected_users'],transactions=len(data.transactions))


def restore_snapshot(connection,manifest):
    data=snapshot_data(connection,manifest)
    assert_baseline(data)
    assert_typed_exists(connection)
    before=accounts(connection,manifest['expected_users'],lock=True)
    if account_digest(before)!=manifest['account_sha256']:raise ValueError('Accounts changed during recovery.')
    tables=physical_tables(connection)
    for table in reversed(tables):connection.execute(delete(table))
    insert_rows(connection,tables,data)
    assert_rows(connection,tables,data)
    if accounts(connection,manifest['expected_users'])!=before:raise ValueError('Authentication changed; recovery aborted.')
    return dict(status='restored-exact-typed-data',users=len(before),transactions=len(data.transactions))


def private_manifest(path,manifest):
    path=Path(path).resolve()
    if not path.is_relative_to(ROOT/'.test-artifacts'):raise ValueError('Keep private manifests inside the ignored .test-artifacts directory.')
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    descriptor=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
    with os.fdopen(descriptor,'w') as stream:
        json.dump(manifest,stream,indent=2);stream.write('\n');stream.flush();os.fsync(stream.fileno())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['check','snapshot','verify','restore'])
    parser.add_argument('--expected-database',required=True)
    parser.add_argument('--expected-users',type=int,default=3)
    parser.add_argument('--data-dir',type=Path,default=ROOT/'The_Complete_Retail_Journey_Sample')
    parser.add_argument('--manifest',type=Path)
    parser.add_argument('--acknowledge-write',action='store_true')
    parser.add_argument('--backup-reference')
    args=parser.parse_args();engine=None
    try:
        write=args.action in ('snapshot','restore')
        if write:
            if not args.acknowledge_write:raise ValueError('Write acknowledgement required.')
            write_authorization(args.expected_database,args.backup_reference,True)
        if args.action!='check' and args.manifest is None:raise ValueError('Manifest path required.')
        if args.action=='snapshot' and args.manifest.exists():raise ValueError('Manifest exists; refuse overwrite.')
        originals=None
        if args.action!='restore':
            originals=validate_datasets(*(args.data_dir/('400_'+name+'.csv') for name in ('households','transactions','products')))
            assert_baseline(originals)
        manifest=None
        if args.action in ('verify','restore'):
            manifest=json.loads(args.manifest.read_text());check_manifest(manifest)
            if manifest['database']!=args.expected_database or manifest['expected_users']!=args.expected_users:
                raise ValueError('Manifest target/account expectation differs.')
        engine=operator_engine()
        if manifest is not None and manifest.get('server')!=(engine.url.host or '').lower():
            raise ValueError('Manifest SQL server differs; refuse cross-server recovery.')
        with engine.begin() as connection:
            assert_target(connection,args.expected_database)
            if write:lock_retail(connection)
            if args.action=='check':
                check_originals(connection,originals,args.expected_users)
                result=dict(status='exact-originals-match',users=args.expected_users)
            elif args.action=='snapshot':
                manifest=prepare_snapshot(connection,originals,args.expected_users)
                manifest['database']=args.expected_database
                manifest['server']=(engine.url.host or '').lower()
                # Persist before commit. If commit fails, verify refuses absent
                # snapshots. Never retry/overwrite blindly after ambiguous commit.
                private_manifest(args.manifest,manifest)
                result=dict(status='snapshot-created',users=args.expected_users)
            elif args.action=='verify':result=verify_snapshot(connection,manifest,originals)
            else:result=restore_snapshot(connection,manifest)
        print(result)  # Only after commit, no raw user hashes or row values.
    except Exception as exc:
        parser.exit(1,'Acceptance operation stopped ('+type(exc).__name__+'). No secrets printed. Keep writes frozen; inspect state after any commit/network error. Snapshots/manifests are never automatically deleted.\n')
    finally:
        if engine is not None:engine.dispose()


if __name__=='__main__':main()
