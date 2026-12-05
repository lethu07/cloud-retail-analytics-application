"""Genuine external US federal-calendar records, with validated provenance cache."""
import hashlib
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import tempfile
import urllib.request

SOURCE = 'Nager.Date public holiday API v3 (US federal holiday families)'
URL = 'https://date.nager.at/api/v3/PublicHolidays/{year}/US'
DOCUMENTATION = 'https://nagerholidays.com/api'
CACHE_DIR = Path(os.environ.get('HOLIDAY_CACHE_DIR', str(Path(__file__).resolve().parents[1] / '.cache' / 'holiday-calendar')))
FEDERAL_NAMES = {"New Year's Day", 'Martin Luther King, Jr. Day', "Washington's Birthday", 'Memorial Day',
                 'Juneteenth National Independence Day', 'Juneteenth', 'Independence Day', 'Labor Day',
                 'Columbus Day', 'Veterans Day', 'Thanksgiving Day', 'Christmas Day'}


class CalendarError(ValueError):
    pass


def digest(records):
    return hashlib.sha256(json.dumps(records,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def parse_records(records,year):
    if not isinstance(records,list) or not records:
        raise CalendarError('Holiday service returned no calendar records.')
    result={}
    for row in records:
        if not isinstance(row,dict) or row.get('countryCode')!='US' or not isinstance(row.get('types'),list) or not all(isinstance(t,str) for t in row['types']):
            raise CalendarError('Invalid holiday response schema.')
        try:
            raw=row['date'];day=date.fromisoformat(raw)
            if day.isoformat()!=raw or day.year not in (year-1,year,year+1):raise ValueError
            name=row['localName'];english=row['name']
            if not isinstance(name,str) or not name.strip() or not isinstance(english,str):raise ValueError
        except (KeyError,TypeError,ValueError):
            raise CalendarError('Invalid holiday date or name.') from None
        # Nager's global flag is not a federal-government flag (e.g. Columbus Day).
        # Filter by named federal families, never synthesize or shift dates.
        if name in FEDERAL_NAMES:
            key=(day,name)
            if key not in result:result[key]=dict(date=day,name=name,english_name=english,types=[])
            result[key]['types']=sorted(set(result[key]['types'])|set(row['types']))
    if not result:
        raise CalendarError('No recognized federal holiday records in response.')
    return sorted(result.values(),key=lambda r:(r['date'],r['name']))


def download(year):
    request=urllib.request.Request(URL.format(year=year),headers={'User-Agent':'RetailAnalyticsEducation/1.0','Accept':'application/json'})
    with urllib.request.urlopen(request,timeout=4) as response:
        payload=response.read(2_000_001)
        if len(payload)>2_000_000:raise CalendarError('Holiday response is too large.')
        return json.loads(payload)


def cached_year(year,cache_dir=None,refresh=False,fetcher=None,now=None):
    cache_dir=Path(cache_dir) if cache_dir is not None else CACHE_DIR
    now=now or datetime.now(timezone.utc)
    path=cache_dir/f'US-{year}.json';cached=None
    try:
        saved=json.loads(path.read_text(encoding='utf-8'))
        stamp=datetime.fromisoformat(saved['retrieved_at'])
        if (saved['schema_version']!=1 or saved['source']!=SOURCE or saved['url']!=URL.format(year=year)
            or saved['year']!=year or stamp.tzinfo is None or stamp>now+timedelta(days=1)
            or saved['sha256']!=digest(saved['records'])):raise CalendarError('Invalid cache provenance.')
        records=parse_records(saved['records'],year)
        cached=(saved,records,stamp)
        if not refresh and now-stamp<timedelta(days=90):
            return records,dict(year=year,status='Cached',retrieved_at=saved['retrieved_at'],url=saved['url'],sha256=saved['sha256'])
    except (OSError,ValueError,KeyError,TypeError):
        pass
    try:
        raw=(fetcher or download)(year)
        records=parse_records(raw,year)
        saved=dict(schema_version=1,source=SOURCE,url=URL.format(year=year),year=year,
                   retrieval_method='HTTPS GET JSON',retrieved_at=now.isoformat(),records=raw,sha256=digest(raw))
        status='Retrieved'
        temporary=None
        try:
            cache_dir.mkdir(parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=cache_dir,delete=False) as stream:
                temporary=Path(stream.name);json.dump(saved,stream,indent=2)
            os.replace(temporary,path)
        except OSError:
            status='Retrieved; cache write unavailable'
        finally:
            try:
                if temporary is not None and temporary.exists():temporary.unlink()
            except OSError:
                pass
        return records,dict(year=year,status=status,retrieved_at=saved['retrieved_at'],url=saved['url'],sha256=saved['sha256'])
    except Exception:
        if cached:
            saved,records,_=cached
            return records,dict(year=year,status='Cached fallback: external retrieval failed',retrieved_at=saved['retrieved_at'],url=saved['url'],sha256=saved['sha256'])
        return [],dict(year=year,status='Unavailable: external retrieval failed; no valid cache',retrieved_at=None,url=URL.format(year=year),sha256=None)


def load_calendar(years,cache_dir=None,refresh=False,fetcher=None,now=None):
    # Adjacent years supply the next/previous holiday around year boundaries.
    required=sorted({y+delta for y in years for delta in (-1,0,1) if 1<=y+delta<=9999})
    merged={};statuses=[]
    for year in required:
        records,status=cached_year(year,cache_dir,refresh,fetcher,now)
        statuses.append(status)
        for row in records:
            merged[row['date'],row['name']]=row
    available=bool(required) and all(s['retrieved_at'] is not None for s in statuses)
    return dict(available=available,records=sorted(merged.values(),key=lambda r:(r['date'],r['name'])) if available else [],
                statuses=statuses,source=SOURCE,documentation=DOCUMENTATION,
                message='Validated provider dates; includes US observed-holiday adjustments. No local-store closure is inferred.' if available else 'External holiday data is unavailable or incomplete. Holiday features and holiday-model results are withheld; no dates are invented.')


def main():
    import argparse
    parser=argparse.ArgumentParser(description="Initialize a genuine holiday cache without accessing a retail database.")
    parser.add_argument("--years",required=True,help="Comma-separated eligible retail years, e.g. 2018,2019")
    parser.add_argument("--refresh",action="store_true")
    args=parser.parse_args()
    try:
        years=[int(y.strip()) for y in args.years.split(',')]
        if not years or any(not 1<=y<=9999 for y in years):raise ValueError
    except ValueError:parser.error("Years must be comma-separated integers from 1 through 9999.")
    result=load_calendar(years,refresh=args.refresh)
    for item in result['statuses']:
        print(f"{item['year']}: {item['status']}; retrieved={item['retrieved_at'] or 'unavailable'}; source={item['url']}")
    print(result['message'])
    if not result['available']:raise SystemExit(1)


if __name__=='__main__':main()
