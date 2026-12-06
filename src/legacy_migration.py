"""Offline legacy-row normalization for the separately approved copy migration.

No connection, file write or data mutation at import. Reuses strict CSV validation.
"""
import csv
import io
from decimal import Decimal, InvalidOperation
try:
    from .retail_data import SCHEMAS, validate_datasets
except ImportError:
    from retail_data import SCHEMAS, validate_datasets


def normalize_legacy_rows(households, transactions, products):
    sources = {}
    for name, records in [('households', households), ('transactions', transactions), ('products', products)]:
        out = io.StringIO(); writer = csv.DictWriter(out, fieldnames=SCHEMAS[name]); writer.writeheader()
        for raw in records:
            if set(raw)!=set(SCHEMAS[name]):
                raise ValueError('Legacy column set differs; do not silently discard extra fields.')
            record = {key: '' if raw[key] is None else str(raw[key]) for key in SCHEMAS[name]}
            if name == 'transactions':
                try:
                    value = Decimal(record['SPEND'])
                    if not value.is_finite():raise ValueError('Legacy spending is not finite.')
                    rounded = value.quantize(Decimal('0.01'))
                except InvalidOperation:
                    raise ValueError('Legacy spending cannot be represented exactly as cents.') from None
                if abs(value-rounded)>Decimal('0.0000001'):
                    raise ValueError('Legacy spending contains material sub-cent values; migration refused.')
                record['SPEND'] = str(rounded)
            writer.writerow(record)
        sources[name] = io.StringIO(out.getvalue())
    data = validate_datasets(sources['households'], sources['transactions'], sources['products'])
    if data.counts.excluded or data.counts.rejected:
        raise ValueError('Migration cannot exclude or reject any existing retail records.')
    return data
