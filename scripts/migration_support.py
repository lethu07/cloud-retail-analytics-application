"""Operator-only utilities. No Flask import, environment fallback or connection at import."""
import hashlib
import importlib
import json
import os
from collections import Counter
from decimal import Decimal
from sqlalchemy import Column, MetaData, Table, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool
from src.retail_data import SCHEMAS
from src.retail_store import define_retail_tables

TABLE_NAMES = ('households', 'products', 'transactions')
BACKUP = 'retail_legacy_v7'
UPLOAD = 'retail_upload_before_v7'
LOCK_SQL = "DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource='retail_dataset_replace',@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=60000; IF @r<0 THROW 50030,'Retail lock unavailable',1;"


def validate_url(value):
    """Require a standalone explicit TLS URL; never borrow Flask/Redis settings."""
    try:
        url = make_url(value)
        options = {k.lower(): v for k,v in url.query.items()}
        if len(options)!=len(url.query):raise ValueError
        if url.drivername != 'mssql+pyodbc' or not url.host or not url.database:
            raise ValueError
        allowed = {'driver','encrypt','trustservercertificate','connection timeout'}
        if set(options)-allowed or any(not isinstance(v,str) for v in options.values()):raise ValueError
        if options.get('encrypt','').lower() not in ('yes','true','mandatory','strict'):raise ValueError
        if options.get('trustservercertificate','').lower() not in ('no','false'):raise ValueError
        if not options.get('driver','').startswith('ODBC Driver '):raise ValueError
    except Exception:
        raise ValueError('Set MIGRATION_DATABASE_URL to an explicit mssql+pyodbc host/database URL with a driver, Encrypt=yes and TrustServerCertificate=no; DSN/query overrides are refused.') from None
    return url


def operator_engine():
    from sqlalchemy import create_engine
    url = validate_url(os.environ.get('MIGRATION_DATABASE_URL',''))
    driver = importlib.import_module('pyodbc')
    driver.pooling = False
    return create_engine(url,poolclass=NullPool)


def assert_target(connection, expected_database):
    actual = connection.scalar(text('SELECT DB_NAME()'))
    if not expected_database or actual != expected_database:
        raise ValueError('Database differs from the explicitly expected target.')
    return actual


def lock_retail(connection):
    if connection.dialect.name=='mssql':connection.execute(text(LOCK_SQL))
    else:connection.exec_driver_sql('BEGIN IMMEDIATE')


def accounts(connection, expected_users=3, lock=False):
    suffix = ' WITH (TABLOCKX,HOLDLOCK)' if lock and connection.dialect.name=='mssql' else ''
    target = 'dbo.[user]' if connection.dialect.name=='mssql' else '"user"'
    rows = [tuple(row) for row in connection.execute(text('SELECT id,username,email,password_hash FROM '+target+suffix+' ORDER BY id'))]
    if len(rows)!=expected_users or len({r[0] for r in rows})!=len(rows):
        raise ValueError('Account count/IDs changed; stop, do not recreate or remove accounts.')
    return rows


def account_digest(rows):
    # A private manifest stores only this digest, never raw password hashes.
    return hashlib.sha256(json.dumps(rows,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()


def assert_baseline(data):
    t=data.transactions
    actual=(len(data.households),len(data.products),len(t),sum(r['SPEND'] for r in t),sum(r['UNITS'] for r in t),
            len({r['HSHD_NUM'] for r in t}),len({r['PRODUCT_NUM'] for r in t}),len({r['BASKET_NUM'] for r in t}),
            len({r['PURCHASE_'] for r in t}),sum(r['HSHD_NUM']=='0010' for r in t))
    if actual!=(400,67284,84609,Decimal('318336.86'),108513,347,24927,8238,68,137):
        raise ValueError('Approved retail baseline mismatch; stop before writes.')


def data_rows(data):return (data.households,data.products,data.transactions)


def row_counter(rows, name):
    return Counter(tuple(row[column] for column in SCHEMAS[name]) for row in rows)


def assert_rows(connection, tables, data):
    for table,expected in zip(tables,data_rows(data)):
        name=next(name for name in TABLE_NAMES if table.name.endswith(name))
        actual=connection.execute(select(table)).mappings().all()
        if row_counter(actual,name)!=row_counter(expected,name):
            raise ValueError('Full-row comparison failed for '+name+'; no values logged.')


def insert_rows(connection,tables,data):
    for table,rows in zip(tables,data_rows(data)):
        for start in range(0,len(rows),500):connection.execute(table.insert(),rows[start:start+500])


def physical_tables(bind):return define_retail_tables(bind)[1:]


def backup_tables(bind):
    metadata=MetaData(schema=UPLOAD if bind.dialect.name=='mssql' else None)
    return [Table(table.name if bind.dialect.name=='mssql' else UPLOAD+'_'+table.name,metadata,
                  *(Column(c.name,c.type,nullable=c.nullable) for c in table.c))
            for table in physical_tables(bind)]


def read_typed(connection,tables):
    from src.retail_data import Counts, RetailData
    rows=[connection.execute(select(table)).mappings().all() for table in tables]
    return RetailData(rows[0],rows[1],rows[2],Counts(original=len(rows[2]),accepted=len(rows[2])))


def assert_typed_exists(connection):
    from src.retail_store import ensure_schema
    for table in physical_tables(connection):
        if not inspect(connection).has_table(table.name,schema=table.schema):
            raise ValueError('Typed retail table missing; refuse recovery DDL.')
    ensure_schema(connection)


def write_authorization(database,backup_reference,acknowledge_existing):
    if not database or not backup_reference or not backup_reference.strip():
        raise ValueError('Writes require an explicit database and verified-backup reference.')
    if database.lower()=='user-db' and not acknowledge_existing:
        raise ValueError('Existing user-db cutover acknowledgement is required.')



def data_digests(data):
    from datetime import date
    def encode(value):
        if isinstance(value,Decimal):return {'decimal':format(value.quantize(Decimal('0.01')),'f')}
        if isinstance(value,date):return {'date':value.isoformat()}
        raise TypeError('Unsupported canonical field type')
    result={}
    for name,rows in zip(TABLE_NAMES,data_rows(data)):
        digest=hashlib.sha256()
        values=[tuple(row[column] for column in SCHEMAS[name]) for row in rows]
        for row in sorted(values,key=repr):
            digest.update(json.dumps(row,default=encode,ensure_ascii=True,separators=(',',':')).encode()+b'\n')
        result[name]=digest.hexdigest()
    return result
