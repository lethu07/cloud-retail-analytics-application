# Retail migration operator runbook — December 6, 2026

Authoritative for this migration. Supersedes earlier two-account commands and
migration instructions. No production execution is authorized by this document.

## State and scope

Target server: retail-analytics-sql-server.database.windows.net, database user-db,
resource group cloud-final-pj. Confirm this hostname/database with the owner before
connecting; never print the entire connection string.

Operator-reported: user-db, 400 households, 67,284 products, 84,609 transactions,
THREE accounts, metadata visibility 1, no duplicates/orphans/date/precision/window/
year issues, retail heaps without keys/indexes; user primary/unique keys exist.
No reported defaults, FKs, checks, triggers, views/procedures, synonyms or explicit
retail object grants. Earliest restore point: December 4, 2026 05:53 UTC; remaining
free compute 87,147 vCore seconds; overage billing disabled. Restore has NOT been
tested. These are operator findings, not Azure queries executed by this agent.

Reviewed GitHub main: 8e57c60c0650360648b6f8adbf6922272cde765e. Local
src/retail_store.py retains that revision's working read projection and physical
factory, with a reviewed MSSQL check-constraint catalog patch. The operator
manifest records both the main baseline and the exact patched source SHA-256. Migration uses define_retail_tables(), never retail_tables(), for
physical staging. No analytical or authentication behavior/settings change is part of this repair.
The shared retail-store catalog fix must eventually be released to the application
write path as well as the operator bundle, under separate release authorization. Authentication experiments retained in the original development checkout are
deliberately excluded from this handover branch and its operator ZIP.

Tools are independent of Flask, Redis, SECRET_KEY and src.configuration. Only
MIGRATION_DATABASE_URL is read for a connection; DATABASE_URL is never inherited.
Use a securely supplied explicit mssql+pyodbc host/database URL, Driver 18,
Encrypt=yes and TrustServerCertificate=no. DSN/ODBC query overrides are rejected.
Do not paste real connection strings, passwords, account hashes or manifests in
chat, source control, screenshots or shell history. None is printed by these tools.

## Current blockers — not permission to proceed

1. Confirm user.id IsIdentity=1. The operator dry-run refuses a different result;
   it does not alter or recreate the user table.
2. Confirm effective permissions using the ACTUAL app database identity, including
   SELECT/INSERT/DELETE on all three dbo retail tables, SELECT/INSERT on dbo.[user],
   sufficient retail metadata visibility and application-lock execution. Admin
   Query Editor results are not proof of runtime access. Do not grant runtime DDL
   or db_owner merely to pass upload. A separate migration identity needs reviewed
   schema/transfer DDL and database VIEW DEFINITION.
3. Confirm storage AND transaction-log headroom for typed staging plus retained
   originals, then an additional typed upload snapshot and indexes. No capacity
   upgrade or billable database is implicitly authorized. Overage disabled can
   pause the database on exhaustion; it is not proof that a long operation finishes.
4. Complete full Python validation: all original rows, canonical keys, duplicate
   basket/product identities, basket household/date/region consistency, categories,
   demographic lengths/null markers, int32 bounds and exact baseline. SQL aggregate
   totals alone do not prove complete row equality.
5. CLOSED for local SQL Server 2022: native DDL, transfer, missing/disabled/untrusted
   check rejection, replacement and both recovery paths passed on the operator's
   local container. This is native SQL execution, not a mock. Azure permissions,
   network, free-tier capacity and HTTP duration remain service-specific checks.
6. Verify independent recovery ownership, access and a restore point covering all
   THREE accounts and the frozen current data. The earliest point is not the
   correct cutover point. No restore has been tested. Explicitly approve any
   recovery cost/resource requirement before production migration.

PITR creates a NEW database; it does not overwrite user-db. Free-offer restore
restrictions mean the recovery target must not be assumed free. Do not click
Restore/Create without owner approval. Retained same-database tables are a fast
logical rollback aid, NOT independent protection against database loss.
Sources: https://learn.microsoft.com/en-us/azure/azure-sql/database/recovery-using-backups
and https://learn.microsoft.com/en-us/azure/azure-sql/database/free-offer-faq .

## Exact next manual action — READ ONLY

Azure Portal > cloud-final-pj > user-db > Query editor. Under an authorized identity:

```sql
SELECT DB_NAME() AS database_name, SYSUTCDATETIME() AS checkpoint_utc,
       @@TRANCOUNT AS open_transactions,
       COLUMNPROPERTY(OBJECT_ID('dbo.[user]'),'id','IsIdentity') AS user_id_is_identity,
       (SELECT COUNT_BIG(*) FROM dbo.[user]) AS users;
SELECT name,type_desc,size*8.0/1024 AS allocated_mb,
       CASE WHEN type=0 THEN FILEPROPERTY(name,'SpaceUsed')*8.0/1024 END AS used_mb
FROM sys.database_files;
SELECT TRY_CONVERT(bigint,DATABASEPROPERTYEX(DB_NAME(),'MaxSizeInBytes')) AS max_database_bytes;
SELECT total_log_size_in_bytes,used_log_space_in_bytes,used_log_space_in_percent
FROM sys.dm_db_log_space_usage;
```

Expected: user-db, no unrelated open transaction, identity 1 and three users.
If log monitoring is denied, have the owner report Portal/log capacity; do not
silently treat denied visibility as sufficient space. Record the checkpoint UTC
for recovery planning. Keep existing free-limit/overage protections unchanged.
Then use the remaining queries in scripts/sql/azure_preflight.sql; repeat effective
permissions under the actual runtime principal. Do not execute any write yet.

## Operator-only bundle and environment

Build locally with `python scripts/package_migration.py`. The ignored artifact is
.artifacts/migration-operator.zip. Its explicit allowlist includes this runbook,
standalone tools, pinned source contracts, three SQL templates and requirements;
NO app.py, login changes, .env, credentials, databases, CSVs or virtual environments.
MIGRATION_BUNDLE_MANIFEST.json records main revision and every source SHA-256.
Verify archive/file hashes after transfer, before execution. No push or deployment
is required to use an operator-only bundle. Do not deploy the entire local checkout.
The catalog patch is also needed by the application write path: an eventual
separately approved application release must include src/retail_store.py's fix
before production upload acceptance. Updating only the operator ZIP will not
change the deployed app's unsupported Inspector call.

Extract into a private directory on an already authorized operator host with
Python 3.11, Microsoft ODBC Driver 18, unixODBC/CA trust where applicable and approved
SQL network access. Install requirements-migration.txt in a private virtualenv.
Use approved secret management to populate MIGRATION_DATABASE_URL; never echo it.
Application session keys and Redis settings are not required and must not change.

The commands below are issued from that bundle root. Replace <ORIGINALS> with the
original CSV directory; no original file is edited. Keep the bundle's
.test-artifacts directory private and excluded from source/submission archives.
Use a control connection independent of the web process, so stopping the app does
not terminate the recovery operator. Do not broaden firewall access casually.

## Optional native LOCAL MSSQL rehearsal

Only an existing, EMPTY local database named retail_migration_test_<suffix> is
accepted. LOCAL_MSSQL_TEST_URL must use literal localhost/127.0.0.1/::1, never a
proxy/tunnel to Azure. No database/server is created. Cloud engine editions and
nonempty databases are refused. Self-signed TLS exceptions, if needed, belong only
to this explicit local rehearsal URL, not MIGRATION_DATABASE_URL.

```sh
# Set LOCAL_MSSQL_TEST_URL securely for an existing empty local scratch database.
LOCAL_MSSQL_REHEARSAL=1 python scripts/rehearse_mssql.py --data-dir <ORIGINALS>
```

This retains local synthetic users and original-data fixtures for inspection. It
executes native injected DDL failure/rollback, successful migration, full-row and
three-account checks, replacement, injected typed-recovery failure, exact recovery
and schema rollback. Capture PASS output and versions. Ordinary unittest never
opts in or connects to this server. Do not substitute Azure when local MSSQL is
unavailable. Local SQLite tests and MSSQL compilation/mocks do not close this gate.

## Reviewed migration sequence — only after blockers close and approval

1. Record the currently working deployed artifact/version and secure settings.
   Capture effective grants/roles. Do NOT change live authentication, session
   secret, Redis configuration, Python runtime or analytical features.
2. Verify the independent backup/recovery plan. Confirm current restoration scope
   includes three accounts. Check available capacity/compute/log space, not only
   the old reported balance. Schedule maintenance and a rollback owner.
3. Run the standalone read-only dry-run:

```sh
python scripts/migrate_legacy_retail.py --expected-database user-db --expected-users 3
```

It checks target, dependencies/synonyms/triggers/schemas/identity and unexpected source indexes/constraints/computed fields, all accounts and
all source rows through the strict validator. It issues no DDL or dataset lock in
read-only mode. If four users now exist, STOP and update the reviewed expectation;
never delete an account to obtain three.
4. Freeze registration, uploads and all other writers. Stop/restrict the app as
   needed. Record a fresh three-user/data checkpoint and verified-backup reference.
   Repeat the dry-run under the freeze if earlier results may have changed.
5. Only with explicit production-migration authorization:

```sh
python scripts/migrate_legacy_retail.py --expected-database user-db --expected-users 3 \
  --execute --acknowledge-existing-database-cutover \
  --backup-reference <APPROVED_CURRENT_RECOVERY_REFERENCE>
```

The reference string is an acknowledgement, NOT proof of a restorable backup.
One transaction holds the replacement app lock and source/account locks. Staging
uses the physical factory and typed constraints, not the read adapter. Every staged
field/row is compared using Counter tuples, preserving multiplicity; source floats
are normalized only for sub-cent binary noise <=0.0000001. Material sub-cent values
stop execution. IDs/nulls/dates follow the same validator as original CSV ingestion.
Original rows are retained unchanged in retail_legacy_v7; typed rows switch to dbo.
Full account tuples are compared case-sensitively in Python. NO dbo.[user] DML/DDL.
Success prints only after commit. Any ambiguous commit/network error means STOP
and inspect types/schema/counts; do not assume rollback or blindly retry.
6. Reapply approved grants as needed. None were reported at object level, but
   schema/database/role permissions must still be checked before AND after.
   Schema transfer can drop object grants. Never grant runtime DDL/admin rights.
7. Run scripts/sql/azure_validate.sql and the stronger read-only validator:

```sh
python scripts/validate_migration.py --expected-database user-db --expected-users 3 \
  --data-dir <ORIGINALS>
```

This checks exact typed contract, complete normalized retained-legacy equality,
full original-CSV equality, trusted/enabled checks/FKs and all three accounts.
Do not proceed on merely matching totals. All expected baselines remain unchanged.
Login-procedure presence is irrelevant to this retail-only migration; keep the
working deployed backend unchanged.
8. Confirm the three existing logins, household 10 (137 sorted rows), search and
   all analytical baselines while restricting other writes. No account recreation.

## CSV upload acceptance — idempotent, full original data

Before acceptance, confirm the deployed application includes the catalog fix.
Main 8e57c60 still calls the unsupported MSSQL Inspector method; deploying only
operator tools does not fix the live upload path. A separately approved minimal
application release is required. Do not publish the unrelated local auth changes.

Do not upload a toy/subset dataset or modify a CSV. Keep unrelated writers and
registration frozen. Maintain all retained schemas and independent recovery.

1. Record original CSV SHA-256; validate complete equality BEFORE the upload:

```sh
python scripts/retail_acceptance.py check --expected-database user-db \
  --expected-users 3 --data-dir <ORIGINALS>
```

A single changed row blocks this check even when all aggregate totals match.
2. After snapshot-write approval, create a fresh typed snapshot in the EXISTING
   DB and an exclusive mode-0600 private manifest. No extra paid DB is created,
   but capacity/compute are consumed; verify headroom first.

```sh
python scripts/retail_acceptance.py snapshot --expected-database user-db \
  --expected-users 3 --data-dir <ORIGINALS> \
  --manifest .test-artifacts/upload-before.json --acknowledge-write \
  --backup-reference <APPROVED_CURRENT_RECOVERY_REFERENCE>
python scripts/retail_acceptance.py verify --expected-database user-db \
  --expected-users 3 --data-dir <ORIGINALS> \
  --manifest .test-artifacts/upload-before.json
```

retail_upload_before_v7 contains all typed rows. The manifest binds server/database target, account
count, private account digest and deterministic retail digests. It contains no raw
password hashes or passwords. Existing snapshots/manifests are NEVER overwritten.
The tool compares complete Counter tuples in addition to digests. If commit is
ambiguous, retain the file/schema and inspect; do not delete/retry automatically.
3. Allow only the designated admin test session. Open a fresh Upload Data page,
   select 400_households.csv, 400_transactions.csv and 400_products.csv. Submit
   once. Capture successful confirmation: original 922008, accepted 84609,
   excluded 837399, rejected 0. A browser timeout is NOT proof of success/rollback.
4. Search household 10: 137 rows in the required order. Confirm all six dashboard
   KPIs and original basket/churn/forecasting baselines. The entire physical data
   stays 400 / 67284 / 84609, with all three accounts.
5. Verify exact equality after the upload using the same verify command. This
   compares against BOTH the protected pre-upload snapshot and validated original
   files, and checks the complete private account digest. Recheck source CSV hashes.
   Successful idempotent replacement changes no final data values, even though the
   app legitimately deletes/reinserts rows inside its atomic transaction.
6. On timeout/failure/mismatch: keep writes frozen and quiesce the web process.
   Confirm any in-flight upload has ended; an upload still parsing CSVs may not yet
   hold the SQL app lock. Do NOT start recovery while it can later commit.
   If the request finished and verify passes, data is unchanged; record HTTP outcome
   honestly. If data differs, after recovery approval:

```sh
python scripts/retail_acceptance.py restore --expected-database user-db \
  --expected-users 3 --manifest .test-artifacts/upload-before.json \
  --acknowledge-write --backup-reference <APPROVED_CURRENT_RECOVERY_REFERENCE>
python scripts/retail_acceptance.py verify --expected-database user-db \
  --expected-users 3 --data-dir <ORIGINALS> \
  --manifest .test-artifacts/upload-before.json
```

Restore validates the snapshot/digests/accounts BEFORE deletes, restores all three
retail tables in FK-safe order in one transaction, then compares every row. It does
not overwrite users or change typed schemas. Injected-failure SQLite tests prove
transaction rollback of partial recovery; native MSSQL remains a rehearsal gate.
If a fourth account appeared or an account changed, STOP for review; do not edit
manifests or remove/reset accounts to force recovery.
7. Preserve snapshots/manifests through the approved retention period. Do not drop
   them in this acceptance test. Reopen normal traffic only after verified recovery
   or successful acceptance. A failed/time-limited HTTP request does not satisfy
   the successful-upload requirement even if server data ultimately matches.

## Migration rollback is different from upload recovery

scripts/sql/rollback_retail.sql defaults both approvals to zero and expects three
accounts. Use only for authorized migration rollback, with no unreconciled writes.
First run validate_migration.py with originals to prove typed/legacy equality.
Do not acknowledge unreconciled writes as reconciled. The SQL template preserves
full account bytes internally, retains failed typed tables and moves
legacy originals back to dbo. Reapply permissions and use the recorded working
read-compatible artifact/settings. CSV upload will reject legacy tables again.
A SQL full-database restore is the independent fallback, not an automatic action.
Do not use schema rollback merely to undo an individual upload; use typed recovery.

## Evidence and limitations

Ordinary tests refuse working SQLite, non-SQLite/native DB connections and network
connections, using isolated scratch DBs only. New tests cover physical API staging,
three-user preservation and changed third/fourth accounts, transaction error paths,
exact row comparisons with equal aggregates, idempotent replacement, typed recovery
and recovery failure rollback, corrupted snapshots and private immutable manifests.
Mocked transaction exits alone are NOT native evidence. The local native run
below now supplies DDL/recovery evidence. No SQL template has been run against
Azure here; an earliest restore point is still not a successful recovery drill.

## Actual local verification for this revision

- Full Python 3.11 regression: **146 tests passed, no skips, 150.754 seconds**.
  All prior analytical/authentication tests remain included. Log is ignored:
  .test-artifacts/migration-final-regression.log.
- Data-free CI configuration: **146 discovered, 139 executed successfully,
  seven original-data tests explicitly skipped, 62.987 seconds**. Original CSV
  access is refused in CI mode. Log: .test-artifacts/migration-final-ci-tests.log.
- Focused operator suite: **18 tests passed**; includes changed third/fourth
  accounts, exact-row detection despite equal totals, snapshot corruption, private
  manifests, cross-server manifest refusal before connect and rollback failures.
- Full-data isolated SQLite exercise verified snapshot, idempotent replacement,
  mutation detection and exact typed recovery for 400 households, 67,284 products,
  84,609 transactions and three synthetic accounts. Original CSV hashes unchanged.
  Log: .test-artifacts/migration-full-data-recovery.log.
- Extracted operator ZIP loads all four entry points in a clean environment with
  only SQLAlchemy, pyodbc and typing-extensions installed. Inherited DATABASE_URL
  cannot select the working DB; missing MIGRATION_DATABASE_URL refuses first.
- Source factory/read contracts retain reviewed main with the explicitly hashed
  MSSQL catalog patch. Working local SQLite checksum
  remains unchanged. Syntax, relative links and whitespace checks pass.
- The earlier unavailable-native result is superseded by the December 6 native
  evidence below. No Azure connection or paid resource was created. Independently
  tested Azure recovery remains a production gate.


## SQL Server 2022 catalog fix and native evidence — December 6

SQLAlchemy 2.1.10's MSSQL get_check_constraints method raises NotImplementedError.
ensure_schema now joins sys.check_constraints, sys.tables and sys.schemas with
bound schema/table parameters. A supplied SQLAlchemy Connection is reused so
uncommitted migration DDL is visible; Engine callers get a scoped connection.
SQLite still delegates to Inspector.get_check_constraints. All three required
transaction check names remain mandatory. MSSQL checks must additionally be enabled
and trusted. Catalog/permission errors are not swallowed. Definitions are returned
unchanged; this is not a permissive fallback or an empty constraint list.

The other used reflection methods (has_table, get_columns, get_pk_constraint,
get_foreign_keys and table existence/create_all checks) were reviewed and exercised
by the native migration/recovery sequence. No other unsupported method was found
in that path. Keep the pinned SQLAlchemy/pyodbc versions and revalidate upgrades.

Read-only inspection of retail_migration_test_local after the reported failure:
400 / 67284 / 84609 rows, three fixture accounts matching every seeded field,
legacy VARCHAR purchase date / FLOAT spending and no migration schemas. Every
canonical retail field/row matched the accepted originals. No repair or rerun was
performed in that database.

Fresh local database: retail_migration_test_20261206_170832_2f076c, container
retail-mssql-test, 127.0.0.1:14330, SQL Server 2022 version 16.0.4315.2, ODBC Driver
18. The operator-created local database is not an Azure resource. Native rehearsal
exit code 0 confirmed:

- Full legacy fixture load and exactly three synthetic accounts.
- Injected transfer failure: actual transactional DDL rollback and preserved users.
- Successful migration, exact typed/retained-legacy/original field/row equality.
- Missing, disabled and enabled-but-untrusted checks rejected; original trusted
  definition restored and accepted.
- Typed snapshot and idempotent replacement; every row and account unchanged.
- Injected recovery failure rollback, exact typed restore and full verification.
- Guarded schema rollback; three accounts unchanged; legacy replacement refused.

The fresh database intentionally ends in legacy dbo after schema rollback, with
all original counts, and retains failed-typed/upload-snapshot schemas as evidence.
It is not stuck halfway through migration. Both old and fresh fixtures are kept.
Native log: ignored .test-artifacts/local-mssql-native-rehearsal.log. No credentials
are logged. These results do NOT verify Azure backup restore, effective cloud
permissions or the synchronous web upload's production timeout.

Final catalog-fix verification:

- Full Python 3.11 regression: **153 passed, no skips, 166.137 seconds**.
- Data-free CI: **153 discovered, 146 passed, seven original-data tests skipped,
  67.416 seconds**.
- Seven new catalog regressions pass: MSSQL engine/connection handling, bound custom
  schema, unchanged SQLite delegation, required/enabled/trusted validation and
  propagation of catalog permission errors. The MSSQL Inspector method is never
  called by this path.
- Read-only post-run inspection confirms BOTH local databases still have canonical
  original-data equality and the exact three seeded account rows. The original
  failed database has no migration schemas; the fresh rehearsal retains its
  expected rollback/snapshot schemas. Neither was dropped or reset.
- The working local SQLite checksum remains unchanged. Original CSVs were read
  only. No credential, Azure operation, Git push or application deployment occurred.
- The bundle manifest records main 8e57c60 baseline hashes and the reviewed catalog
  patch hash. Any subsequent source change requires revalidation before packaging.


## Clean handover branch scope

handover/database-migration is based on remote main
8e57c60c0650360648b6f8adbf6922272cde765e. Only the reviewed catalog fix, standalone
migration/validation/recovery tools, supporting normalization, SQL templates,
regression tests and this runbook are included. Authentication, app settings,
application dependencies, workflow and analytical modules are unchanged from main.
The earlier development suite's SQL-backed login experiments are not part of this
branch. Four normalization/staging tests were extracted into test_legacy_migration.py
without carrying those unrelated authentication tests or modules.

Only .github/workflows/main_retail-analytics.yml exists on this baseline. Push
filters name main only; deployment additionally requires workflow_dispatch,
refs/heads/main and deploy=true. Pushing the handover branch cannot invoke that
workflow's Azure deployment job. External integrations were not queried on Azure.
No push, merge or deployment was performed while preparing this branch.

Prior 153-test results above describe the original development checkout. The clean
handover has its own regression results recorded below. Native-rehearsal source
files are byte-identical to that reviewed code; raw logs and fixture databases are
intentionally excluded from Git and the source/operator archive.


Clean handover verification (this worktree, not the development checkout):

- Python 3.11: **147 passed**, no skips, **161.669 seconds**.
- Python 3.12: **147 passed**, no skips, **137.186 seconds**.
- CI-style Python 3.12: **147 discovered, 140 passed, seven original-data tests
  explicitly skipped**, **38.018 seconds**.
- Scope: main's 118 tests plus 29 migration/constraint regressions. Six unrelated
  SQL-backed-login tests from the development checkout were intentionally omitted.
- Operator implementation hashes match the already successful SQL Server 2022
  rehearsal source. No native SQL connection, production database access or Azure operation occurred
  during handover preparation; SQLite tests used memory/scratch databases and
  datasets were read-only test inputs in an ignored directory. No data, logs, virtual environments or generated ZIPs are committed.
- Authentication/configuration, application dependency files, environment template,
  analytical modules and GitHub workflow are byte-for-byte unchanged from main.
