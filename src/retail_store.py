"""Typed retail tables and atomic content replacement for SQLite and Azure SQL."""
import sqlite3

from sqlalchemy import (
    BigInteger, CheckConstraint, Column, Date, ForeignKey, Index,
    Integer, MetaData, Numeric, String, Table, and_, cast,
    delete, event, extract, func, inspect, literal_column, or_, select, text,
)
from sqlalchemy.engine import Connection, Engine

try:
    from .retail_data import identifier
except ImportError:
    from retail_data import identifier


@event.listens_for(Engine, "connect")
def sqlite_foreign_keys(connection, _):
    if isinstance(connection, sqlite3.Connection):
        connection.execute("PRAGMA foreign_keys=ON")


def eligible_predicate(column):
    """Use this predicate for shared date-window SQL, including future analytics."""
    return or_(
        and_(extract("month", column).in_((8, 10, 12)), extract("day", column) >= 25),
        and_(extract("month", column).in_((9, 11)), extract("day", column) >= 24),
    )


def define_retail_tables(engine):
    """Define the physical tables used for schema checks and writes."""
    metadata = MetaData(schema="dbo" if engine.dialect.name == "mssql" else None)

    h = Table(
        "households", metadata,
        Column("HSHD_NUM", String(19), primary_key=True),
        Column("L", String(1), nullable=False),
        *(Column(c, String(200)) for c in (
            "AGE_RANGE", "MARITAL", "INCOME_RANGE", "HOMEOWNER",
            "HSHD_COMPOSITION", "HH_SIZE", "CHILDREN",
        )),
        CheckConstraint("L IN ('Y', 'N')", name="ck_households_loyalty"),
    )

    p = Table(
        "products", metadata,
        Column("PRODUCT_NUM", String(19), primary_key=True),
        *(Column(c, String(200), nullable=False) for c in (
            "DEPARTMENT", "COMMODITY", "BRAND_TY",
        )),
        Column("NATURAL_ORGANIC_FLAG", String(1), nullable=False),
        CheckConstraint(
            "NATURAL_ORGANIC_FLAG IN ('Y', 'N')", name="ck_products_organic",
        ),
    )

    t = Table(
        "transactions", metadata,
        Column("BASKET_NUM", String(19), primary_key=True),
        Column("HSHD_NUM", String(19), ForeignKey(h.c.HSHD_NUM), nullable=False),
        Column("PURCHASE_", Date, nullable=False),
        Column("PRODUCT_NUM", String(19), ForeignKey(p.c.PRODUCT_NUM), primary_key=True),
        Column("SPEND", Numeric(14, 2), nullable=False),
        Column("UNITS", Integer, nullable=False),
        Column("STORE_R", String(200), nullable=False),
        Column("WEEK_NUM", Integer, nullable=False),
        Column("YEAR", Integer, nullable=False),
    )

    t.append_constraint(CheckConstraint(
        eligible_predicate(t.c.PURCHASE_), name="ck_transactions_required_dates",
    ))
    t.append_constraint(CheckConstraint(
        t.c.YEAR == extract("year", t.c.PURCHASE_), name="ck_transactions_year",
    ))
    t.append_constraint(CheckConstraint(
        t.c.WEEK_NUM.between(1, 53), name="ck_transactions_week",
    ))
    Index("ix_transactions_household_date", t.c.HSHD_NUM, t.c.PURCHASE_)
    Index("ix_transactions_product", t.c.PRODUCT_NUM)
    return metadata, h, p, t


def retail_tables(engine):
    """Return the tables used by household and analytics queries."""
    metadata, households, products, transactions = define_retail_tables(engine)
    if engine.dialect.name != "mssql":
        return metadata, households, products, transactions

    # The original Azure dataset stores dates such as 28-SEP-19 as varchar.
    # Convert before filtering, ordering, or returning the date to Python.
    columns = []
    for column in transactions.c:
        if column.name == "PURCHASE_":
            column = func.try_convert(
                literal_column("date"), column, literal_column("106"), type_=Date(),
            ).label("PURCHASE_")
        elif column.name == "SPEND":
            column = cast(column, Numeric(14, 2)).label("SPEND")
        columns.append(column)

    transactions_for_read = select(*columns).subquery("retail_transactions")
    return metadata, households, products, transactions_for_read


class RetailSchemaError(RuntimeError):
    pass


def inspect_check_constraints(bind, inspector, table):
    """MSSQL has no portable Inspector implementation; use its system catalog.

    Reuse a supplied Connection so migration sees its own uncommitted DDL. Never
    fall back to an empty list or suppress a reflection/permission error.
    """
    if bind.dialect.name != "mssql":
        return inspector.get_check_constraints(table.name, schema=table.schema)
    statement = text("""
        SELECT cc.name, cc.definition AS sqltext,
               cc.is_disabled, cc.is_not_trusted
        FROM sys.check_constraints AS cc
        JOIN sys.tables AS tbl ON tbl.object_id = cc.parent_object_id
        JOIN sys.schemas AS sch ON sch.schema_id = tbl.schema_id
        WHERE sch.name = :schema_name AND tbl.name = :table_name
    """)
    parameters = {"schema_name": table.schema or "dbo", "table_name": table.name}
    if isinstance(bind, Connection):
        return [dict(row) for row in bind.execute(statement, parameters).mappings()]
    with bind.connect() as connection:
        return [dict(row) for row in connection.execute(statement, parameters).mappings()]


def ensure_schema(engine):
    """Never silently overwrite legacy untyped tables or touch the user table."""
    metadata, h, p, t = define_retail_tables(engine)
    inspector = inspect(engine)

    for table in (h, p, t):
        if not inspector.has_table(table.name, schema=table.schema):
            continue

        columns = {
            c["name"]: c
            for c in inspector.get_columns(table.name, schema=table.schema)
        }
        actual_pk = set(
            inspector.get_pk_constraint(table.name, schema=table.schema)["constrained_columns"]
        )

        if set(columns) != set(table.c.keys()) or actual_pk != {c.name for c in table.primary_key}:
            raise RetailSchemaError(
                "Legacy retail schema detected. Back up and explicitly migrate the retail "
                "tables to the typed schema before replacement; authentication data must be preserved."
            )

        for column in table.c:
            actual = columns[column.name]["type"]
            if (
                actual._type_affinity is not column.type._type_affinity
                or columns[column.name]["nullable"] != column.nullable
                or (
                    isinstance(column.type, Numeric)
                    and (actual.precision, actual.scale) != (column.type.precision, column.type.scale)
                )
                or (isinstance(column.type, String) and actual.length != column.type.length)
            ):
                raise RetailSchemaError(
                    "Retail column types do not match the required typed schema; "
                    "an explicit migration is required."
                )

        if table is t:
            foreign_keys = {
                tuple(fk["constrained_columns"])
                for fk in inspector.get_foreign_keys(table.name, schema=table.schema)
            }
            if not {("HSHD_NUM",), ("PRODUCT_NUM",)} <= foreign_keys:
                raise RetailSchemaError(
                    "Retail foreign keys are missing; an explicit migration is required."
                )

            reflected_checks = inspect_check_constraints(engine, inspector, table)
            checks = {constraint["name"]: constraint for constraint in reflected_checks}
            required_checks = {
                "ck_transactions_required_dates", "ck_transactions_year", "ck_transactions_week",
            }
            if not required_checks <= checks.keys():
                raise RetailSchemaError(
                    "Retail date constraints are missing; an explicit migration is required."
                )
            if engine.dialect.name == "mssql" and any(
                checks[name]["is_disabled"] or checks[name]["is_not_trusted"]
                for name in required_checks
            ):
                raise RetailSchemaError(
                    "Retail date constraints must be enabled and trusted; explicit repair is required."
                )

    metadata.create_all(engine)
    return h, p, t


def replace_datasets(engine, data):
    """Replace validated retail data in one transaction, preserving existing users."""
    h, p, t = ensure_schema(engine)
    with engine.begin() as connection:
        if engine.dialect.name == "mssql":
            from sqlalchemy import text

            connection.execute(text(
                "DECLARE @r int; "
                "EXEC @r = sp_getapplock @Resource='retail_dataset_replace', "
                "@LockMode='Exclusive', @LockOwner='Transaction', @LockTimeout=60000; "
                "IF @r < 0 THROW 50001, 'Retail replacement lock unavailable', 1;"
            ))

        for table in (t, p, h):
            connection.execute(delete(table))
        for table, records in ((h, data.households), (p, data.products), (t, data.transactions)):
            for start in range(0, len(records), 500):
                connection.execute(table.insert(), records[start:start + 500])


def household_query(engine, hshd_num):
    _, h, p, t = retail_tables(engine)
    return (
        select(
            t.c.HSHD_NUM, t.c.BASKET_NUM, t.c.PURCHASE_.label("DATE"), t.c.PRODUCT_NUM,
            p.c.DEPARTMENT, p.c.COMMODITY, t.c.SPEND, t.c.UNITS, t.c.STORE_R,
            *(h.c[name] for name in (
                "L", "AGE_RANGE", "MARITAL", "INCOME_RANGE", "HOMEOWNER",
                "HSHD_COMPOSITION", "HH_SIZE", "CHILDREN",
            )),
        )
        .select_from(t.join(h, t.c.HSHD_NUM == h.c.HSHD_NUM).join(p, t.c.PRODUCT_NUM == p.c.PRODUCT_NUM))
        .where(t.c.HSHD_NUM == identifier(hshd_num, "HSHD_NUM"), eligible_predicate(t.c.PURCHASE_))
        .order_by(
            cast(t.c.HSHD_NUM, BigInteger), cast(t.c.BASKET_NUM, BigInteger), t.c.PURCHASE_,
            cast(t.c.PRODUCT_NUM, BigInteger), p.c.DEPARTMENT, p.c.COMMODITY,
        )
    )


def fetch_household(engine, hshd_num):
    with engine.connect() as connection:
        return connection.execute(household_query(engine, hshd_num)).mappings().all()


def normalize_database_url(url):
    if url.startswith("mssql://"):
        return url.replace("mssql://", "mssql+pyodbc://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url
