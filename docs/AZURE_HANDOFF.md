# Deployment-freeze handoff

Prepared December 5, 2026. Analytical feature development is frozen. No Azure access,
GitHub push, merge, deployment, resource creation or production-data mutation has
been performed. All resource state below remains unverified. Phase 7 results are
historical; this document records the subsequent security/isolation checkpoint.

## Local database safety and account recreation

An SQLite online-backup API snapshot was made while opening the working source
read-only: `.test-artifacts/backups/users-20261205-181951-EST.sqlite3`.
`PRAGMA integrity_check` returned `ok`; all four table counts match: households
400, products 67,284, transactions 84,609, users 0. The sidecar manifest records
source/backup SHA-256. Both files have mode 0600 and are ignored by Git and excluded
from both archives. The source hash was unchanged by backup. No account recovery
or destructive operation was attempted. The snapshot contains the restored state,
not accounts lost during the previous test incident.

To manually recreate an ordinary local test account (the following is an operator
instruction, not an action executed by this handoff):

```sh
cd /Users/prajwalkarnam/cloud-retail-analytics-application
source .venv/bin/activate
export APP_ENV=development
unset WEBSITE_SITE_NAME
export DATABASE_URL="sqlite:///$(pwd)/instance/users.db"
export LOGIN_RATE_LIMIT_STORAGE_URI=memory://
# Set a stable local SECRET_KEY securely; do not paste it into Git or screenshots.
python -m flask --app src.app run --host 127.0.0.1 --port 5000
```

Open `http://127.0.0.1:5000`, use Sign up with a new local test username, test email
and a unique password of at least eight characters. Do not put production
credentials into this local app. For a local upload administrator, set the exact
`RETAIL_ADMIN_USERS` name before starting the process, and run
`python -m flask --app src.app create-admin --username APPROVED_LOCAL_NAME --email APPROVED_TEST_EMAIL`
in a terminal with the same explicit local settings; password entry is hidden.
The command refuses existing accounts and does not reset anyone's password.

## Isolation verification

Every current `test_*.py` imports `security_client` before `src.app`. That helper
unconditionally sets SQLite memory, testing environment, local secret and memory
throttle configuration, clears Azure site autodetection, and verifies both Flask
configuration and the actual SQLAlchemy engine. A process-wide audit hook rejects
SQLite outside `.test-artifacts` or memory and rejects Python network connects.
A SQLAlchemy `do_connect` guard rejects non-SQLite before native ODBC DBAPI
connection, which would bypass Python socket hooks. The loader CLI subprocess is
also launched through the isolation helper. Each module is imported independently
in subprocesses with inherited working-SQLite and dummy-production-MSSQL settings.
Direct working-file SQLite/SQLAlchemy access, SQLite ATTACH bypasses, native-driver and socket attempts
are explicitly tested for rejection. The final source SHA-256 is compared with
the backup manifest after the suite.

These guards protect the audited suite against accidental database access; they
are not an operating-system sandbox against malicious tests, raw native libraries,
or unguarded new subprocesses. Review new test code and retain filesystem/network
isolation in CI. CI mode additionally rejects opening original CSV files in the original dataset directory and explicitly
skips all seven original-data acceptance tests (six classes plus one web-upload
method). The earlier Phase 7 CI simulation missed that method; it is corrected
before this checkpoint. Original CSVs are read for local full acceptance; they are not database
connections and must remain unchanged.

## Production login throttling

`src/login_throttling.py` installs Flask-Limiter after CSRF registration. Limits
apply only to POST login, after valid CSRF: **five attempts per normalized account
per minute** and **30 attempts per direct peer address per minute**, using moving
windows. All attempts, including successes, consume budget; counters expire and
are not permanent account locks. HMAC account keys avoid raw usernames in Redis.
Limits return sanitized HTTP 429 with Retry-After; backend errors deny login with
sanitized HTTP 503. No automatic memory fallback is enabled.

Production settings require an authenticated TLS `rediss://` URI, reject query
parameters that could override TLS checks, and explicitly require certificate
verification. Redis has bounded connection/read timeouts. All Gunicorn workers
and instances must use the same backend, namespace and stable SECRET_KEY. The
local development memory backend does not coordinate processes and is not allowed
in production. See [Flask-Limiter configuration](https://flask-limiter.readthedocs.io/en/stable/configuration.html)
for backend sharing and failure behavior.

The tests execute the actual Redis moving-window Lua against a shared in-process
fakeredis emulator using two independently initialized Flask/Limiter instances.
They cover combined account budgets across addresses/casing, username spraying,
spoofed X-Forwarded-For, 429/Retry-After and Redis outage without authentication.
They do not verify a real Redis server, actual Gunicorn worker network paths or
Azure TLS/ACLs. Those are deployment acceptance gates.

Limitations: account limits can be abused to deny a known user's login temporarily;
a distributed spray of many users/IPs needs perimeter controls. No proxy headers
are trusted. Azure's immediate peer address may group users behind the platform
proxy, causing conservative shared-IP limits. Verify actual proxy behavior; do
not add ProxyFix or blindly trust client-supplied forwarding headers. If reliable
per-client keys are needed, configure an authenticated/restricted ingress and
verify its exact trusted-hop topology before changing this policy. Do not disable
throttling merely to pass cloud smoke tests. No password recovery, email
verification, bot detection or MFA is implemented. A Redis restart/eviction may
reset counters; use an isolated namespace, monitored capacity and an appropriate
no-eviction policy. Operators must authorize any extra service/cost first.

## Exact information to request from the teammate

Send metadata through the normal project channel; secret values must use an
approved secret store, never chat, source, the report or screenshots.

| Item | Evidence in this repository | Teammate must confirm/provide |
|---|---|---|
| App Service | Workflow `app-name: retail-analytics`, slot `Production` | Exact existing app resource name, Linux hosting type, plan/slot, resource ID and ownership; confirm the YAML target is correct |
| Resource group | Not recorded | Exact App Service group and SQL/Redis groups if different |
| Subscription and tenant | Not recorded | Subscription ID/name, tenant ID, correct directory and scoped access invitation; no subscription-wide Owner role is required merely to deploy |
| Azure SQL | Only environment-driven configuration | Existing server FQDN, database name, schema/default schema, firewall/private endpoint, authentication method, operator and runtime identities; no passwords in the response |
| Existing URL | No verified URL in source | Actual HTTPS URL/custom domain and whether access restrictions apply; do not infer URL from app name |
| Current runtime | CI requests Python 3.12; startup uses Gunicorn | Actual live Python version, Linux stack, current startup command, ODBC drivers, CA trust and available memory/request limits |
| Workflow and branch | `.github/workflows/main_retail-analytics.yml`; main push validates; explicit main-branch manual dispatch can deploy | Actual GitHub repo/permissions, live Deployment Center source, any competing deployment workflows, main protection and production environment approval rules |
| Deployment authentication | Existing publish-profile secret reference in YAML; value not inspected | Secret availability/target/rotation owner and permitted SCM publishing-auth policy; if disabled, owner-approved migration to OIDC is separate work |
| Login-throttle backend | New `LOGIN_RATE_LIMIT_STORAGE_URI` requirement | Existing authorized Redis TLS endpoint/port, credential/ACL delivery, supported Lua commands, persistence/eviction, network access and cost owner; none is provisioned here |
| Backup and migration | Typed reference DDL and refusal of legacy retail schemas | Current schema/dependencies, authentication table, backup/PITR retention and verified restore point, approved non-serving copy, freeze/cutover window and rollback owner |
| Permissions | Runtime and DDL permissions are distinct | App configuration/deployment rights, GitHub secret/environment rights, SQL runtime grants, temporary migration/restore grants, Redis data-plane permissions |

Required application/platform setting names:

- `APP_ENV=production`
- `SECRET_KEY` (stable secret, at least 32 characters)
- `DATABASE_URL` (`mssql+pyodbc`, ODBC Driver 18, `Encrypt=yes`, `TrustServerCertificate=no`; percent-encode credentials)
- `RETAIL_ADMIN_USERS` (exact verified administrator usernames)
- `HOLIDAY_CACHE_DIR=/home/data/retail-holidays`
- `LOGIN_RATE_LIMIT_STORAGE_URI` (authenticated `rediss://` with no query overrides)
- `SCM_DO_BUILD_DURING_DEPLOYMENT=true` (App Service platform build setting)

`WEBSITE_SITE_NAME` is supplied by App Service and activates production safeguards;
it is not a secret to copy locally. `SMOKE_USERNAME`/`SMOKE_PASSWORD` are temporary
operator-shell inputs for read-only smoke checks, not required app settings.

Minimum permissions should be scoped to the required resources: App Service Reader
for inspection and Website Contributor (or equivalent narrow custom actions) for
configuration/deployment; GitHub workflow execution plus authorized maintainers
for secrets/environment approvals. Azure SQL control-plane access does **not**
automatically grant database access. Runtime SQL needs scoped SELECT/INSERT/DELETE
for the three retail tables and SELECT/INSERT on `dbo.[user]`, plus metadata
visibility; explicit init/migration uses a separate authorized DDL identity.
Backup/restore/copy, firewall changes and grants require the owner-assigned actions
for the existing SQL resources; role assignment requires an authorized RBAC
administrator. Redis runtime needs the required limiter data/script commands only.
Do not request subscription Owner or SQL db_owner for the normal application.
Microsoft documents [App Service deployment credentials](https://learn.microsoft.com/en-us/azure/app-service/deploy-configure-credentials)
and [GitHub deployment authentication](https://learn.microsoft.com/en-us/azure/app-service/deploy-github-actions).
The existing publish-profile workflow requires permitted SCM basic publishing
authentication; do not enable it against the owner's policy. OIDC is Microsoft's
preferred alternative and requires separate reviewed workflow/access setup.

## Ordered manual Azure deployment checklist — not executed

1. Obtain the metadata and scoped access above. Confirm existing resources and
   approved cost boundaries. Stop if SQL, Redis, permissions or backup ownership
   is unknown. No new resource is implicitly authorized.
2. Review the local checkpoint and allowlisted runtime ZIP. Verify full local
   original-data tests pass and secrets/data/IDE/venv files are excluded. Record
   artifact hash and dependency versions. Any later push or merge needs separate
   authorization; none is performed here.
3. Authorized owner inspects current Azure runtime, startup, driver/network state,
   app URL, active artifact/version, settings and deployment paths. Capture secure
   backups of current settings/secret references and matched code for rollback.
4. Verify a restorable Azure SQL backup/PITR point with the owner, authentication
   row counts and a maintenance freeze. Use an explicitly authorized non-serving
   database copy. Inventory legacy retail schema, foreign keys, triggers/views
   and dependent users. Never drop or replace `dbo.[user]`.
5. Review the typed DDL against the COPY. If incompatible retail tables must be
   replaced, approve those exact three tables and dependency order separately.
   Use a temporary migration-capable identity; run explicit `init-schema` and
   `python -m src.upload_initial_data` on that copy with reviewed settings. Startup
   performs no automatic production DDL. Verify 400/67,284/84,609 counts, household
   10 =137, all analytics baselines and preserved authentication. Reapply scoped
   runtime grants after recreated tables. Do not run blindly against live SQL.
6. Confirm Python 3.12, system unixODBC + Microsoft ODBC Driver 18 + CA trust and
   actual pyodbc connectivity. Configure HTTPS Only/TLS >=1.2, secure settings
   listed above, persistent holiday directory, reviewed network/firewall rules,
   ingress traffic controls and monitoring. Configure Startup Command exactly:
   `bash startup.sh`. It executes
   `gunicorn --bind 0.0.0.0:8000 --workers 1 --threads 2 --timeout 180 src.app:app`.
7. Verify the existing authenticated TLS Redis backend using target-host access.
   Check required Lua/ACL commands, TLS verification, shared counters across
   workers/instances, 429/Retry-After and a controlled staging outage returning
   503 without affecting unrelated pages. Check how Azure represents peer IPs.
8. On staging with approved settings, initialize calendar cache via
   `python -m src.holiday_calendar --years 2018,2019`. Verify genuine provenance,
   persistence and cold/cached-offline behavior. No local ignored cache is shipped.
9. Only after separate release authorization, place reviewed code on the approved
   main branch. Main push builds/tests but does not deploy. Run manual workflow
   dispatch on main with `deploy=true`, approved production environment and the
   correct existing deployment credentials. If manual artifact deployment is
   chosen instead, the owner must approve that path; do not bypass branch gates.
10. Check build/startup logs without exposing secrets, install consistency, HTTPS
    and secure cookies. Bootstrap only a verified administrator if needed; confirm
    ordinary users cannot replace datasets. Log in below the limit; use read-only
    `scripts/smoke_http.py --url ACTUAL_HTTPS_URL --allow-remote` with securely
    supplied smoke credentials and the original baseline. Complete browser,
    charts/filters, household/search, forecasting and latency checks. Test actual
    three-file replacement on a disposable/non-serving copy; full Azure upload
    timeouts/atomicity are still unverified. CLI is preferred for initial bulk load.
11. Authorize cutover only after acceptance and write-freeze checks. Retain old
    application, database and matched settings/SECRET_KEY for rollback. If a gate
    fails, stop/cancel cutover; restore matched code/DB/settings and reconcile any
    post-cutover writes rather than discarding them. Verify rollback on staging.
12. Capture redacted cloud screenshots and exact version/test evidence. Record
    actual HTTPS URL, runtime, SQL migration and cache/throttle verification.
    Assemble the final report after these checks; no DOCX is generated here.

## Remaining blockers and next action

Cloud resource names beyond the YAML app target, actual URL/runtime, access,
ODBC/SQL compatibility, verified backup/legacy migration, production settings,
real shared Redis behavior, calendar initialization and cloud smoke remain
unverified. No extra cloud service may be created without explicit authorization.

**Next manual action:** ask the teammate to complete the infrastructure table,
especially resource group/subscription, exact SQL server/database, current URL and
runtime, and availability of an existing authorized TLS Redis backend. Share no
secret values in that response. Obtain the verified backup/migration owner before
scheduling deployment.

## Final local verification results

- Full release suite: **118 tests passed, no skips, 117.904 seconds**. Log:
  ignored `.test-artifacts/freeze-release-full-tests.log`.
- Data-free CI configuration: **118 discovered, 111 executed successfully,
  seven original-data tests skipped, 26.110 seconds**. The audit guard was active;
  an additional explicit probe refused opening the original transaction CSV before
  file access. Log: ignored `.test-artifacts/freeze-release-ci-tests.log`.
- Standalone isolation/throttle suite: **11 tests passed in 18.359 seconds**,
  including 14 independent module-import subprocesses, real limiter Lua in the
  emulator, window recovery and backend failure. No real Redis or Azure endpoint
  was contacted.
- Source and backup SHA-256 values still match the original backup manifest;
  both integrity checks return `ok`, and all four table counts match. Working
  accounts remain zero. Original-file acceptance tests verify unchanged CSV hashes.
- Dependency consistency (`pip check`), startup shell syntax, relative documentation
  links and archive integrity/exclusion checks pass. Index contains 50 allowed
  files; runtime ZIP contains 29 files; source-review ZIP contains 50. Source and
  index signature review found no private keys, provider tokens or embedded publish
  profiles. Blank `.env.example`, secret-name references and clearly synthetic test
  fixtures are retained; real credentials/private configuration are excluded.
- Local IDE settings, virtual environments, original CSVs, working/backup databases,
  credentials files and caches remain ignored and excluded. All analytical modules
  are unchanged. No cloud verification is claimed.
