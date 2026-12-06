"""Shared, strict CSV validation. Originals are read only; no database access here."""
import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

SCHEMAS = {
    "households": ("HSHD_NUM", "L", "AGE_RANGE", "MARITAL", "INCOME_RANGE", "HOMEOWNER", "HSHD_COMPOSITION", "HH_SIZE", "CHILDREN"),
    "products": ("PRODUCT_NUM", "DEPARTMENT", "COMMODITY", "BRAND_TY", "NATURAL_ORGANIC_FLAG"),
    "transactions": ("BASKET_NUM", "HSHD_NUM", "PURCHASE_", "PRODUCT_NUM", "SPEND", "UNITS", "STORE_R", "WEEK_NUM", "YEAR"),
}
DEMOGRAPHICS = SCHEMAS["households"][2:]
NULLS = {"", "null", "none", "nan", "n/a", "na"}


@dataclass
class Counts:
    original: int = 0
    accepted: int = 0
    excluded: int = 0
    rejected: int = 0

    def summary(self):
        return (f"Transactions: original {self.original:,}; accepted {self.accepted:,}; "
                f"excluded by date window {self.excluded:,}; rejected {self.rejected:,}.")


class ValidationError(ValueError):
    def __init__(self, errors, counts=None):
        self.errors = errors
        self.counts = counts or Counts()
        super().__init__("Validation failed: " + "; ".join(errors))


@dataclass
class RetailData:
    households: list
    products: list
    transactions: list
    counts: Counts


def identifier(value, field):
    """Canonical zero-padded source IDs; also accepts unpadded numeric input."""
    value = str(value).strip()
    if not re.fullmatch(r"[0-9]+", value) or int(value) > 9223372036854775807:
        raise ValueError(f"{field} must be a nonnegative integer identifier within BIGINT range")
    return str(int(value)).zfill(4 if field == "HSHD_NUM" else 8)


def purchase_date(value):
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        fmt = "%Y-%m-%d"
    elif re.fullmatch(r"[0-9]{2}-[A-Za-z]{3}-[0-9]{2}", value):
        fmt = "%d-%b-%y"
    else:
        raise ValueError("PURCHASE_ must use DD-MMM-YY or YYYY-MM-DD")
    try:
        return datetime.strptime(value, fmt).date()
    except ValueError:
        raise ValueError("PURCHASE_ contains an invalid calendar date") from None


def eligible_date(day):
    return (day.month in (8, 10, 12) and day.day >= 25) or (day.month in (9, 11) and day.day >= 24)


def integer(value, field, low=-2147483648, high=2147483647):
    if not re.fullmatch(r"[+-]?[0-9]+", value):
        raise ValueError(f"{field} must be an integer")
    result = int(value)
    if not low <= result <= high:
        raise ValueError(f"{field} is outside its supported range")
    return result


def money(value):
    try:
        result = Decimal(value)
        if not result.is_finite() or abs(result) > Decimal("999999999999.99") or result != result.quantize(Decimal("0.01")):
            raise InvalidOperation
        return result.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise ValueError("SPEND must be finite decimal money with at most two fractional digits") from None


def rows(source, table):
    """Yield normalized records. Detach wrappers so caller-owned uploads stay open."""
    owned = isinstance(source, (str, Path))
    stream = open(source, "r", encoding="utf-8-sig", newline="") if owned else source
    wrapper = None
    if not isinstance(stream, io.TextIOBase):
        wrapper = io.TextIOWrapper(stream, encoding="utf-8-sig", newline="")
        stream = wrapper
    try:
        reader = csv.reader(stream, strict=True)
        header = next(reader, None)
        if header is None:
            raise ValueError(f"{table}: CSV is empty")
        header = [c.strip().lstrip("\ufeff") for c in header]
        if len(header) != len(set(header)) or set(header) != set(SCHEMAS[table]):
            raise ValueError(f"{table}: expected columns {', '.join(SCHEMAS[table])}")
        count = 0
        for line, values in enumerate(reader, 2):
            count += 1
            if len(values) != len(header):
                yield line, None
            else:
                yield line, {c: v.strip() for c, v in zip(header, values)}
        if count == 0:
            raise ValueError(f"{table}: CSV has no data records")
    finally:
        if wrapper is not None:
            wrapper.detach()
        if owned:
            stream.close()


def clean(record, table):
    if record is None:
        raise ValueError("record has the wrong number of columns")
    for field, value in record.items():
        if value.lower() in NULLS:
            if table == "households" and field in DEMOGRAPHICS:
                record[field] = None
            else:
                raise ValueError(f"{field} is required")
        elif field in ("HSHD_NUM", "PRODUCT_NUM", "BASKET_NUM"):
            record[field] = identifier(value, field)
        elif len(value) > 200:
            raise ValueError(f"{field} exceeds 200 characters")
    if table == "households" and record["L"] not in ("Y", "N"):
        raise ValueError("L must be Y or N")
    if table == "products" and record["NATURAL_ORGANIC_FLAG"] not in ("Y", "N"):
        raise ValueError("NATURAL_ORGANIC_FLAG must be Y or N")
    if table == "transactions":
        record["PURCHASE_"] = purchase_date(record["PURCHASE_"])
        record["YEAR"] = integer(record["YEAR"], "YEAR", 1, 9999)
        if record["YEAR"] != record["PURCHASE_"].year:
            raise ValueError("YEAR disagrees with PURCHASE_")
        record["WEEK_NUM"] = integer(record["WEEK_NUM"], "WEEK_NUM", 1, 53)
        record["UNITS"] = integer(record["UNITS"], "UNITS")
        record["SPEND"] = money(record["SPEND"])
    return record


def validate_datasets(households, transactions, products):
    errors = []
    error_count = 0
    counts = Counts()
    dimensions = {}
    keys = {}

    def issue(message):
        nonlocal error_count
        error_count += 1
        if len(errors) < 20:
            errors.append(message)

    for table, source, key in (("households", households, "HSHD_NUM"), ("products", products, "PRODUCT_NUM")):
        result = []
        seen = set()
        try:
            for line, record in rows(source, table):
                try:
                    record = clean(record, table)
                    if record[key] in seen:
                        raise ValueError(f"duplicate {key}")
                    seen.add(record[key])
                    result.append(record)
                except ValueError as exc:
                    issue(f"{table}, CSV record {line}: {exc}")
        except (ValueError, UnicodeError, csv.Error):
            issue(f"{table}: invalid CSV, encoding, empty file, or schema; expected {', '.join(SCHEMAS[table])}")
        dimensions[table] = result
        keys[table] = seen

    accepted = []
    baskets = {}
    line_keys = set()
    try:
        for line, record in rows(transactions, "transactions"):
            counts.original += 1
            try:
                record = clean(record, "transactions")
                if record["HSHD_NUM"] not in keys["households"]:
                    raise ValueError("HSHD_NUM has no matching household")
                if record["PRODUCT_NUM"] not in keys["products"]:
                    raise ValueError("PRODUCT_NUM has no matching product")
                basket = record["BASKET_NUM"]
                identity = (record["HSHD_NUM"], record["PURCHASE_"], record["STORE_R"])
                if basket in baskets and baskets[basket] != identity:
                    raise ValueError("BASKET_NUM refers to inconsistent households, dates, or regions")
                baskets[basket] = identity
                key = (basket, record["PRODUCT_NUM"])
                if key in line_keys:
                    raise ValueError("duplicate basket/product transaction key")
                line_keys.add(key)
                if eligible_date(record["PURCHASE_"]):
                    accepted.append(record)
                    counts.accepted += 1
                else:
                    counts.excluded += 1
            except ValueError as exc:
                counts.rejected += 1
                issue(f"transactions, CSV record {line}: {exc}")
    except (ValueError, UnicodeError, csv.Error):
        issue(f"transactions: invalid CSV, encoding, empty file, or schema; expected {', '.join(SCHEMAS['transactions'])}")
    if errors:
        if error_count > len(errors):
            errors.append(f"{error_count - len(errors)} additional validation errors")
        raise ValidationError(errors, counts)
    return RetailData(dimensions["households"], dimensions["products"], accepted, counts)
