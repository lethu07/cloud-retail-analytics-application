# Azure deployment readiness runbook

**Prepared locally only. No Azure resources, credentials, database contents, costs,
pushes or deployments have been accessed/changed during this phase.** Commands
below are for a future authorized operator. Do not execute remote steps without
approval, resource-owner confirmation and an agreed backup/cost plan.

## 1. Runtime and startup

Target the existing **Linux App Service with Python 3.12**, matching the locally
tested interpreter and CI definition. Do not provision/upgrade a plan merely to
follow this document. Confirm actual runtime support on the intended app.
The entry point is `src.app:app`, not root `app:app`.

Proposed App Service startup setting:

```text
bash startup.sh
```

The versioned script executes exactly:

```sh
gunicorn --bind 0.0.0.0:8000 --workers 1 --threads 2 --timeout 180 src.app:app
```

One worker limits memory amplification from synchronous CSV validation, Plotly and
scikit-learn imports. Two threads allow limited concurrent requests; measure the
actual plan before scaling. Startup performs no migration, CSV import, package
installation or holiday download. See Microsoft's [custom startup guidance](https://learn.microsoft.com/en-us/azure/developer/python/configure-python-web-app-on-app-service).

The 180-second worker timeout is not a promise that uploads complete within that
period. Microsoft's [request-timeout guidance](https://learn.microsoft.com/en-us/troubleshoot/azure/app-service/web-request-times-out-app-service)
describes an approximately 240-second Linux front-end timeout; increasing Gunicorn
timeouts does not remove it. Initial full loading belongs in the CLI. Measure SQL
load time, worker memory, parallel requests and proxy upload limits on staging.
The application allows 200 MiB requests; platform/proxy limits can be lower.

## 2. Required settings (no secret values)

Configure through App Service settings or an approved secrets facility, not Git,
logs, screenshots, command-line passwords, publish-profile files or archives.
`.env.example` contains names/placeholders only; the application code does not
load a `.env` file.

| Setting | Purpose |
|---|---|
| `APP_ENV=production` | Fail-closed production mode; Azure `WEBSITE_SITE_NAME` also activates it |
| `SECRET_KEY` | Stable random secret of at least 32 characters, shared across processes/restarts |
| `DATABASE_URL` | Explicit encrypted Azure SQL `mssql+pyodbc` URL; no production SQLite fallback |
| `RETAIL_ADMIN_USERS` | Comma-separated exact usernames authorized for full dataset replacement |
| `HOLIDAY_CACHE_DIR=/home/data/retail-holidays` | Writable persistent external calendar directory; verify persistence on the selected app |
| `SCM_DO_BUILD_DURING_DEPLOYMENT=true` | App Service/Oryx platform setting so the runtime ZIP's requirements are installed |

Enable **HTTPS Only**, require current TLS settings (at least TLS 1.2), and install
the application shared Redis login-throttle configuration described in [AZURE_HANDOFF.md](AZURE_HANDOFF.md), plus a suitable traffic policy at the production perimeter
before exposing the app publicly. This app does not implement
account recovery/email verification. Production login throttling now uses a shared authenticated TLS Redis backend; see the handoff. Never treat the development
server or random local session-key fallback as production configuration.

Production cookies are Secure, HttpOnly and SameSite=Lax; sessions expire after
eight hours. POST forms require session-bound CSRF tokens, including signup,
login, logout, search and authorized upload. Login/signup rotate session state.
HTML is private/no-store, with framing/content-sniffing protections and HSTS in
production. No proxy-header trust or redirect loop has been introduced; enforce
HTTPS at the App Service front end.

## 3. Azure SQL / pyodbc requirements

Both the Python `pyodbc` package AND system unixODBC/Microsoft driver libraries are
needed. `pip install pyodbc` alone is not system-driver verification. The local Mac
lacks the pyodbc system runtime; SQLite tests do not exercise it. Nothing about
Azure's installed driver was queried.

Microsoft [documents typical App Service drivers](https://learn.microsoft.com/en-us/sql/connect/python/mssql-django/deploy-azure-app-service?view=sql-server-ver17),
but the operator must inspect the actual image with `odbcinst -q -d` and
`python -c "import pyodbc; print(pyodbc.drivers())"`. Prefer **ODBC Driver 18 for SQL
Server**, `msodbcsql18`, unixODBC and appropriate CA certificates. If absent, stop
and use a reviewed supported image/install procedure from [Microsoft's Linux
driver instructions](https://learn.microsoft.com/en-us/sql/connect/odbc/linux-mac/installing-the-microsoft-odbc-driver-for-sql-server?view=sql-server-ver17).
Do not improvise runtime package installation in the startup script.

URL shape, with placeholders only:

```text
mssql+pyodbc://DB_USER:URL_ENCODED_PASSWORD@SERVER.database.windows.net:1433/DATABASE?driver=ODBC+Driver+18+for+SQL+Server&Encrypt=yes&TrustServerCertificate=no&Connection+Timeout=15
```

Percent-encode credentials/URL components correctly in a trusted environment.
A URL-encoded `odbc_connect` connection string is also supported. Explicit
`Encrypt=yes` and `TrustServerCertificate=no` are required in production; ODBC
braced values are parsed without confusing password semicolons with options.
Do not bypass certificate validation to make connectivity work. Connection timeout
is distinct from query/HTTP timeouts. Configure firewall/private networking for
the intended app, not blanket public access, and verify DNS/server identity.

Use an operator/migration principal for DDL. The web principal should have only
required permissions: retail/user reads, user insertion for registration, and
retail INSERT/DELETE for authorized replacement; not `db_owner`. Ensure table
metadata is inspectable for schema validation. Use dbo as the expected default
schema for authentication. After recreation, reapply reviewed scoped grants.

## 4. Explicit schema and administrator initialization

Production import/startup does NOT call `db.create_all()`. Under reviewed settings
and a migration-capable operator identity, run:

```sh
python -m flask --app src.app init-schema
```

This creates missing typed tables and the user table. It does not change existing
columns, drop tables or silently migrate legacy data. Legacy retail schemas are
refused. `[retail_schema_mssql.sql](retail_schema_mssql.sql)` is a reference DDL
snapshot generated by SQLAlchemy, NOT an executed migration.

Bootstrap an allowlisted administrator from an operator-controlled terminal:

```sh
python -m flask --app src.app create-admin --username APPROVED_USERNAME --email APPROVED_EMAIL
```

Password entry is hidden and confirmed; stored passwords are hashed. The username
must exactly match `RETAIL_ADMIN_USERS`. Public production signup cannot claim a
reserved administrator username, even with different casing. For an existing
account, verify ownership before granting its username; the command never resets
someone else's password or replaces existing authentication rows.

## 5. Legacy migration, backup and rollback

A live migration is NOT authorized or executed here. The preferred approach is
reviewed blue/green database cutover, avoiding an in-place destructive surprise:

1. Confirm resource owner, app/DB names, permissions, allowed cost and maintenance
   window. Capture current code artifact, runtime/settings (without leaking
   values), schema and baseline counts. Verify a restorable Azure SQL backup/PITR
   point with the owner; a CSV export is not a backup of authentication/schema.
2. Freeze registration and uploads during the cutover validation window. Restore
   a backup into a separately approved non-serving database/copy and verify its
   authentication table row count and required columns. Keep original DB/code
   untouched for rollback. Restore/resource creation requires separate approval.
3. Inspect dependencies, foreign keys, views/triggers and old schema on the COPY.
   Review the typed reference DDL against it. If dropping/recreating only the
   COPY's three retail tables is necessary, do so under an explicitly reviewed
   migration plan: child transactions before products/households. Stop on unknown
   dependencies. **Never drop/replace `dbo.[user]` or other unrelated tables.**
   This document is not an automatic DROP script.
4. Run `init-schema` on the approved copy and import validated originals (or the
   approved latest complete retail set) through `python -m src.upload_initial_data`.
   Prefer the environment URL over putting a secret URL on the CLI. Validate all
   files before writes; replacement DML is one transaction. Reapply scoped web
   grants after DDL and verify User counts/hashes are preserved.
5. Check 400/67,284 dimensions, 84,609 transactions, zero unmatched keys, dates,
   types, six-column household sorting, household 10's 137 rows, dashboard,
   basket/risk/forecast baselines, login and administrator-only upload on staging.
   Failed DML must restore the preceding retail contents; CLI/local tests prove
   that mechanism, not the live driver's transaction behavior.
6. Only after authorization and staging smoke success, point the existing app to
   the reviewed green DB/artifact and restart in the maintenance window. Record
   actual HTTPS URL and evidence. Do not infer cloud success from deployment status.
7. On failure, restore the previous matched code artifact AND connection/settings,
   keep the previous stable secret, restart and repeat smoke checks. The original
   database remains the rollback source. Reconcile any post-cutover registrations
   or uploads before rollback; do not discard them silently. Retain backups until
   owner sign-off and the rollback window expires.

Do not run the initial loader against a legacy/live DB hoping it migrates it: it
refuses incompatible schemas. The approval step must precede any actual resource
changes or destructive migration commands.

## 6. Holiday calendar initialization and outage behavior

The ignored local `.cache` is NOT in the deployment ZIP. Configure the persistent
cache directory, confirm write permissions/persistence, then warm using accepted
data years (original sample: 2018,2019):

```sh
python -m src.holiday_calendar --years 2018,2019
```

This standalone command does not connect to a retail database. It retrieves the
required genuine years plus adjacent years for date-distance features, records
provenance/checksums, and exits nonzero if no valid calendar can be obtained.
Refresh explicitly with `--refresh` when appropriate. Keep service egress to the
fixed HTTPS provider available, or seed validated authorized cache files.

A fresh valid cache is preferred for 90 days; a validated older cache survives a
retrieval failure with a visible fallback status. Without a valid complete cache,
calendar/mean models remain available, holiday features/results are withheld,
and unrelated pages still operate. Test both cold-offline and cached-offline
behavior on staging. Never invent replacement dates or assume cache durability.

## 7. Artifact, workflow and smoke gates

`python scripts/package_source.py` builds `.artifacts/python-app.zip` with root
requirements/startup and src modules/templates/static files. It excludes data,
DBs, .env files, secrets/certificates, caches, Git, .DS_Store and virtualenvs.
The ZIP root contains `src/app.py`; do not add an extra parent directory.

The workflow now uses Python 3.12 and pip checks, then synthetic/security tests.
Original data is not in Git; those acceptance tests are skipped only through an
explicit CI flag. Full local original-data acceptance is required before release.
The runtime artifact is explicit, not the whole checkout. Main pushes validate;
deployment requires a main-branch manual dispatch with `deploy=true`, the existing
publish-profile secret and an owner-configured protected production environment.
Confirm the workflow's `retail-analytics` app/Production slot match reality.
A secret identifier in YAML is not evidence that the secret/resource exists.

Local smoke (existing baseline demo account; credentials in a secure environment):

```sh
python scripts/smoke_http.py --url http://127.0.0.1:5000
```

For a separately authorized remote run, pass `--url ACTUAL_HTTPS_URL --allow-remote`.
Set `SMOKE_USERNAME`/`SMOKE_PASSWORD` securely; neither is logged. Smoke does no
signup, upload, schema write or Azure API operation. It checks protected pages and
original-baseline markers, but does not replace browser/date/sort/upload acceptance.
A cold offline holiday source may correctly withhold the holiday model, causing
the baseline smoke to fail until the genuine cache is available.

After authorized deployment: verify unauthenticated redirects, signup/login/
logout/CSRF, HTTPS cookie flags, household 10, search/empty/invalid input, all chart
filters and tables, original metrics, calendar provenance and source-offline
behavior. Test replacement/rollback on a non-serving copy with authorized data,
not by casually replacing the only production dataset. Capture clean screenshots
and logs, without credentials, emails or session tokens in submission artifacts.


## Deployment-freeze addendum

[AZURE_HANDOFF.md](AZURE_HANDOFF.md) supersedes Phase 7's open login-throttling
item: the application now enforces shared Redis moving-window account/IP limits.
Set `LOGIN_RATE_LIMIT_STORAGE_URI` securely to an authenticated `rediss://` endpoint
without query parameters. Confirm an existing authorized backend, ACLs, TLS trust,
private network reachability, supported Lua commands, and cross-worker counter
behavior before production. Redis failure denies login (503), with no in-memory
fallback. No backend is provisioned by this audit.
