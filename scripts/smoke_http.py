"""Read-only analytical page smoke test using an EXISTING demo account.

Only login/session state changes. No registration, uploads, schema writes or Azure
API calls. Remote HTTPS access requires the explicit --allow-remote switch.
"""
import argparse
from html.parser import HTMLParser
import http.cookiejar
import os
from urllib.parse import urlencode,urlsplit
from urllib.request import build_opener,HTTPCookieProcessor,Request


class TokenParser(HTMLParser):
    token=None
    def handle_starttag(self,tag,attrs):
        values=dict(attrs)
        if tag=='input' and values.get('name')=='csrf_token':self.token=values.get('value')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',default='http://127.0.0.1:5000')
    parser.add_argument('--allow-remote',action='store_true')
    args=parser.parse_args();parts=urlsplit(args.url)
    local=parts.hostname in ('localhost','127.0.0.1','::1')
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ('','/'):
        parser.error('Use a base URL without credentials, query or path.')
    if (not local and (not args.allow_remote or parts.scheme!='https')) or parts.scheme not in ('http','https'):
        parser.error('Remote access requires explicit --allow-remote and HTTPS.')
    username,password=os.environ.get('SMOKE_USERNAME'),os.environ.get('SMOKE_PASSWORD')
    if not username or not password:parser.error('Set SMOKE_USERNAME and SMOKE_PASSWORD for an existing demo account.')
    origin=args.url.rstrip('/');opener=build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
    try:
        with opener.open(origin+'/',timeout=30) as response:
            html=response.read().decode();form=TokenParser();form.feed(html)
        if not form.token:raise ValueError('Login form token missing.')
        request=Request(origin+'/login',data=urlencode(dict(username=username,password=password,csrf_token=form.token)).encode())
        with opener.open(request,timeout=30) as response:
            if 'Welcome,' not in response.read().decode():raise ValueError('Authentication failed.')
        checks={'/hshd10':('Data for HSHD_NUM = 10',),'/search_hshd?hshd_num=10':('Showing 137 row(s)',),
                '/dashboard':('Understand the shopping journey','318,336.86','108,513'),'/basket-analysis':('Discover what belongs together','8,201'),
                '/customer-churn':('Understand customer disengagement','2,248.16','96.72%'),'/demand-forecasting':('Prepare for sampled-window demand','329.35')}
        for path,markers in checks.items():
            with opener.open(origin+path,timeout=180) as response:
                html=response.read().decode()
                if response.status!=200 or any(marker not in html for marker in markers):raise ValueError('Page/baseline smoke check failed.')
            print(f'PASS {path}')
    except Exception:
        parser.exit(1,'Smoke test failed. Verify login, baseline data and logs; credentials/internal exceptions were not printed.\n')
    print('Authenticated page smoke checks passed. This does not replace original-data, browser, upload, ODBC or cloud verification.')


if __name__=='__main__':main()
