"""Fail-closed production configuration; never opens a database connection."""
from datetime import timedelta
from urllib.parse import urlsplit
from sqlalchemy.engine import make_url
try:
    from .retail_store import normalize_database_url
except ImportError:
    from retail_store import normalize_database_url


def odbc_options(value):
    """Split ODBC settings without treating semicolons in braced values as options."""
    parts=[];part=[];braced=False;i=0
    while i<len(value):
        char=value[i]
        if char=='{' and not braced:braced=True
        elif char=='}' and braced:
            if i+1<len(value) and value[i+1]=='}':part.extend('}}');i+=2;continue
            braced=False
        if char==';' and not braced:parts.append(''.join(part));part=[]
        else:part.append(char)
        i+=1
    if braced:raise ValueError('Invalid DATABASE_URL ODBC options.')
    parts.append(''.join(part));options={}
    for part in parts:
        if '=' in part:
            key,val=part.split('=',1);key=key.strip().lower()
            if key in ('encrypt','trustservercertificate') and key in options:raise ValueError('Duplicate TLS settings in DATABASE_URL.')
            options[key]=val.strip().strip('{}').lower()
    return options


def settings(environ):
    production=environ.get('APP_ENV','').lower()=='production' or bool(environ.get('WEBSITE_SITE_NAME'))
    secret=environ.get('SECRET_KEY','')
    url=normalize_database_url(environ.get('DATABASE_URL') or 'sqlite:///users.db')
    throttle_url = environ.get('LOGIN_RATE_LIMIT_STORAGE_URI', 'memory://')
    if production:
        try:
            throttle = urlsplit(throttle_url)
            if (throttle.scheme != 'rediss' or not throttle.hostname or
                not throttle.password or throttle.query or throttle.fragment):
                raise ValueError
        except ValueError:
            raise ValueError('Production requires LOGIN_RATE_LIMIT_STORAGE_URI using authenticated rediss:// without query overrides.') from None
        if len(secret)<32 or not secret.strip():raise ValueError('Production requires a stable SECRET_KEY of at least 32 characters.')
        if not environ.get('DATABASE_URL'):raise ValueError('Production requires an explicit DATABASE_URL.')
        try:
            parsed=make_url(url)
            if parsed.drivername!='mssql+pyodbc':raise ValueError
            options=odbc_options(parsed.query['odbc_connect']) if 'odbc_connect' in parsed.query else {k.lower():str(v).lower() for k,v in parsed.query.items()}
            if options.get('encrypt') not in ('yes','true','mandatory','strict') or options.get('trustservercertificate') not in ('no','false'):
                raise ValueError
        except Exception:
            raise ValueError('Production DATABASE_URL must use mssql+pyodbc with Encrypt=yes and TrustServerCertificate=no.') from None
    return dict(LOGIN_RATE_LIMIT_STORAGE_URI=throttle_url,
                LOGIN_RATE_LIMIT_ENABLED=production or environ.get("APP_ENV", "").lower() != "testing",
                PRODUCTION=production,SECRET_KEY=secret or None,SQLALCHEMY_DATABASE_URI=url,
                SQLALCHEMY_ENGINE_OPTIONS=dict(pool_pre_ping=True,pool_recycle=1800),
                SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SECURE=production,SESSION_COOKIE_SAMESITE='Lax',
                PERMANENT_SESSION_LIFETIME=timedelta(hours=8),MAX_CONTENT_LENGTH=200*1024*1024,
                RETAIL_ADMIN_USERS={v.strip() for v in environ.get('RETAIL_ADMIN_USERS','').split(',') if v.strip()})
