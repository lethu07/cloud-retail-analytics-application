# Retail Cloud Analytics Application

A Flask/Jinja/Plotly application for exploring the supplied Retail Journey sample,
with validated data replacement, household lookup, analytics, purchase associations,
explainable disengagement risk and external-calendar demand evaluation.

**Status: implemented and tested locally; Azure deployment, live SQL connectivity
and internet accessibility have not been verified.** Do not infer cloud success
from the workflow file. Record the real HTTPS URL after authorized smoke tests.

Team: Thu Le; **replace Member 2 and Member 3 with the actual contributors before
submission**. Confirm the assignment's dataset distribution link and citation.

## Architecture

```mermaid
flowchart LR
    CSV[Three original CSV files] --> V[Shared normalization and validation]
    V --> F[Mandatory sampled-window filter]
    F --> DB[Typed SQLite locally / Azure SQL intended]
    DB --> APP[Authenticated Flask and Jinja pages]
    APP --> P[Plotly charts and tables]
    API[Nager.Date US holiday API] --> CACHE[Validated external calendar cache]
    CACHE --> MODEL[Training-only Ridge pipelines]
    DB --> MODEL
    MODEL --> APP
```

## Dataset acquisition and immutable originals

Obtain the exact **The_Complete_Retail_Journey_Sample** archive from the
assignment's authorized distribution. The distribution URL/license was not
provided in the repository; the team must supply the correct citation rather than
substitute a similarly named dataset. Extract these files under
`The_Complete_Retail_Journey_Sample/`:

| Original file | Rows | Columns |
|---|---:|---:|
| `400_households.csv` | 400 | 9 |
| `400_products.csv` | 67,284 | 5 |
| `400_transactions.csv` | 922,008 | 9 |

The original date span is 2018-08-17 to 2020-08-15. Originals are read only, ignored
by Git and excluded from source/deployment archives. Full acceptance tests require
them locally and compare hashes before/after. Do not commit raw retail data or
assume it is included in a source download. Detailed quality checks and holiday
provenance are retained in [PHASE_HISTORY.md](docs/PHASE_HISTORY.md).

## Current local setup (Python 3.12)

Use Python 3.12 with `hashlib.scrypt` support. The tested Mac interpreter is
`/opt/homebrew/bin/python3.12`; elsewhere use your installed `python3.12`.
From the repository root:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-test.txt
python -m pip check
export APP_ENV=development
export DATABASE_URL="sqlite:///$(pwd)/instance/users.db"
export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export RETAIL_ADMIN_USERS=local-admin
python -m flask --app src.app init-schema
python -m src.upload_initial_data
python -m flask --app src.app create-admin --username local-admin --email admin@example.com
python -m src.holiday_calendar --years 2018,2019
python -m flask --app src.app run --host 127.0.0.1 --port 5000
```

The administrator command prompts for a password without echoing it. Normal users
can register through the homepage. Keep a local secret stable across related
processes; production requires a securely stored stable secret. Do not commit any
secret. A pre-existing administrator account is not reset by the command: verify
its owner before granting its exact username in `RETAIL_ADMIN_USERS`.

`init-schema` creates missing typed retail/user tables but refuses incompatible
legacy retail schemas. `upload_initial_data` validates everything before loading
and preserves authentication. It defaults to original filenames in the dataset
directory; `--data-dir` supports another location. For validation without writes,
use `python -m src.transaction_initial_filter`; optional `--output NEW.csv` refuses
to overwrite files. The application code does not load `.env`; do not rely on optional Flask CLI
dotenv behavior. `.env.example` lists setting names only. Explicitly export local settings to avoid inheriting a remote
operator URL into a local server.

## Assignment requirements and pages

### Requirement 1: ML overview and CLV model selection

**Linear Regression** predicts a continuous outcome as a weighted sum of input features. It is interpretable and provides a useful baseline, but an unmodified model cannot capture complex nonlinear relationships or interactions.

**Random Forest Regression** averages predictions from many decision trees trained on bootstrap samples with randomized feature subsets. It captures nonlinear patterns and interactions while reducing the variance of individual trees, although interpretation and extrapolation are limited.

**Gradient Boosting** adds trees sequentially to reduce a chosen prediction loss. It can model complex relationships accurately, but learning rate, tree complexity and iteration count require careful validation to control overfitting.

**Selected model: Random Forest Regression.** Historical spending, purchase frequency, loyalty membership and available household attributes could predict spending in a defined future observation horizon after appropriate preprocessing. Missing demographics should remain explicit, and temporal validation must prevent future information entering features. The restricted shopping windows support sampled future-spending estimation; they do not establish full customer lifetime value or profitability, which require broader history, margins and retention assumptions. Model selection is documented; no operational CLV prediction is claimed.

### Requirement 2: authenticated web application

`/` provides username/email/password registration and login; logout is POST.
Passwords are hashed; all POST forms have CSRF protection. Production protects
reserved administrator usernames, requires explicit secure configuration, enables
secure cookies and does not create schemas on startup. **Public cloud access is
not yet verified.**

### Requirement 3: datastore and household 10

Typed households, products and transactions join at `/hshd10`. Sort order is
numeric HSHD_NUM, numeric BASKET_NUM, PURCHASE_, numeric PRODUCT_NUM, DEPARTMENT,
COMMODITY. Household 10 has 137 eligible rows. SQLite behavior is verified; Azure
SQL DDL/query compilation is tested, but a live datastore and migration are not.

### Requirement 4: household search

`/search_hshd` accepts numeric/padded household IDs, parameterizes queries, preserves
sort order and distinguishes empty matches from database failures.

### Requirement 5: CSV replacement

`/upload` is restricted to explicitly configured administrators. It requires all
three CSVs, validates schemas/types/keys/basket identity/references and dates before
replacement, and shows original/accepted/excluded/rejected counts. One transaction
replaces retail contents; failures roll back and user accounts remain intact.
The request limit is 200 MiB. Confirm updates through search and analytical pages.
Production initial loading should use the CLI rather than a long HTTP request.

### Requirement 6: interactive dashboard

`/dashboard` has six KPI cards, year/month/region/department/commodity/loyalty
filters, eight charts, tables and generated descriptive recommendations. Category
filters select line items and may represent only part of a basket. Basket value
is matching net spending / distinct matching baskets; frequencies use active
households. Unknown income remains visible; no currency is assumed.

### Requirement 7: market basket analysis

`/basket-analysis` uses SPEND > 0 and UNITS > 0, deduplicating each commodity or
product per basket. All represented baskets, including singletons, stay in the
support denominator. Joint support = n(A∩B)/N, confidence(A→B) = n(A∩B)/n(A), lift =
N×n(A∩B)/(n(A)×n(B)); both directions are evaluated. Sparse pair counting uses
lossless marginal pruning and a workload guard. Defaults: support 1%, confidence
30%, lift 1.20 and 50 co-purchases; recommendations apply additional evidence floors
and make no causal claim. Tables, three charts and controls update from the DB.

### Requirement 8: disengagement risk

`/customer-churn` compares shared observed day-of-month coverage across two years.
Activity uses positive purchases; net spending retains signed values. The score is
0.35 frequency decline + 0.30 spending decline + 0.20 active-window decline +
0.15 trailing sampled-window inactivity, each component bounded 0–100. Low <30,
Medium 30–<60, High ≥60 by default. At least two baseline purchase baskets across
two active windows, two shared windows and positive baseline net spending are
required; otherwise history is insufficient/unscored. These are heuristic risk
categories, not confirmed churn. The page includes sensitivity, six charts and a
searchable/sortable evidence/recommendation table.

### Requirement 9: external calendar and predictive evaluation

`/demand-forecasting` joins genuine Nager.Date US federal-family provider dates,
including observed-holiday adjustments. The cache records sources, retrieval dates,
method and canonical payload hashes; no dates are invented. Calendar features are
month, weekday and window position; external features add holiday indicator and
capped days until/since holidays. Pipelines fit preprocessing and Ridge (fixed
alpha=10) on training years only; the latest year is a chronological holdout.
Training mean, calendar Ridge and calendar+holiday Ridge share holdout dates.
MAE, RMSE, WAPE, four charts, observed-date results and recommendations are shown.
These are historical holdout predictions, not actual future forecasts.

## Mandatory date and data policies

Every ingestion and analytical path enforces August 25–31, September 24–30,
October 25–31, November 24–30 and December 25–31 in every applicable year. No
excluded transaction records enter training, features or evaluation. New retail
tables also enforce a date CHECK. Column/value whitespace is trimmed, padded nulls
are recognized, identifiers remain canonical zero-padded strings, dates are typed,
and signed spending/units are preserved. Missing demographics are unknown.
Never fill missing Christmas Day, excluded dates or unobserved categories with
zero demand. Association activity policies do not change canonical data.

## Verified original-data analytical results

| Metric | Verified result |
|---|---:|
| Original / eligible / excluded transaction rows | 922,008 / 84,609 / 837,399 |
| Households / products in dimensions | 400 / 67,284 |
| Active households / filtered products / baskets | 347 / 24,927 / 8,238 |
| Net spending / average net basket value | 318,336.86 / 38.64 |
| Net units / observed dates | 108,513 / 68 |
| Household 10 rows / baskets / net spending | 137 / 16 / 738.13 |
| Positive-purchase baskets / multi-commodity / multi-product | 8,201 / 6,553 / 7,048 |
| Default commodity rules / product rules | 191 / 0 |
| Churn Low / Medium / High | 284 / 34 / 7 |
| Insufficient History / Not Scored | 10 / 65 |
| Repeat observed households / rate | 324 / 335 = 96.72% |
| High-risk historical baseline spending (not predicted loss) | 2,248.16 |

Forecasting uses 34 eligible dates in 2018 to predict 34 in 2019:

| Model | MAE | RMSE | WAPE |
|---|---:|---:|---:|
| Training mean | 390.62 | 472.76 | 24.02% |
| Calendar Ridge | 340.86 | 421.30 | 20.96% |
| Calendar + holiday Ridge | 329.35 | 407.66 | 20.25% |

Holiday features improve MAE by 3.38% against calendar Ridge in one small holdout.
There are no training holiday-day observations and only one holdout holiday date.
No Christmas Day demand is inferred. Complete formulas, top rules, household risk
records and source provenance are in [development evidence](docs/PHASE_HISTORY.md).

## Tests and local smoke checks

```sh
python -B -m unittest discover -s tests -v
python -m pip check
```

The complete local suite must run with original CSVs and without
`RETAIL_SKIP_ORIGINAL_DATA_TESTS=1`. The public CI workflow explicitly sets that
flag because assignment data is not committed; it skips original-data acceptance
classes while exercising synthetic/security tests. CI is not equivalent to the
complete local baseline and has not been run remotely during this work.

`python scripts/smoke_http.py` tests the baseline using an EXISTING demo account
from `SMOKE_USERNAME` and `SMOKE_PASSWORD` in a secure environment. It does not
register, upload, or modify data. Remote HTTPS testing additionally requires
`--url ACTUAL_HTTPS_URL --allow-remote` and explicit authorization; it has not been
run against Azure. Full browser review and original-data acceptance remain required.

## Production settings, deployment and submission

[DEPLOYMENT.md](docs/DEPLOYMENT.md) is the current runbook for Python 3.12,
Gunicorn, ODBC/TLS, environment variables, initialization, legacy migration,
backup/rollback, cache warming and smoke tests. [FINAL_AUDIT.md](docs/FINAL_AUDIT.md)
records the rubric, verification status, remaining blockers and screenshot list.

Proposed Azure startup: `bash startup.sh`, wrapping
`gunicorn --bind 0.0.0.0:8000 --workers 1 --threads 2 --timeout 180 src.app:app`.
The workflow now builds/tests on main but deploys only through an explicit manual
main-branch dispatch with `deploy=true`; a protected production environment must
be configured by the owner. No push, merge, deployment or cloud resource change
has occurred. A workflow declaration or successful local run does not prove Azure
availability.

`python scripts/package_source.py` produces an allowlisted runtime ZIP;
`--submission` includes source, tests and documentation. Both exclude originals,
DBs, environments, credentials files, caches, Git internals and .DS_Store. Review
source for embedded secrets before distributing. The final DOCX report is not
created in this phase.

Known limitations: Azure SQL/ODBC/network/deployment unverified; legacy schema
migration still manual; synchronous ingestion/analytics require memory/timeout
measurement; production requires a verified shared Redis throttle backend and suitable
perimeter traffic controls; heuristic association/risk methods are not causal
or validated probabilities; forecasts use sparse samples and no uncertainty
intervals. Team metadata, dataset citation and actual cloud URL remain manual
submission tasks.


## Deployment freeze and handoff

See [AZURE_HANDOFF.md](docs/AZURE_HANDOFF.md) for the exact teammate information
request, ordered manual checklist, local-account recreation and shared login
throttling. Production now requires `LOGIN_RATE_LIMIT_STORAGE_URI` pointing to an
**existing authorized authenticated Redis TLS endpoint** (`rediss://`), with no
query overrides. No Redis/cloud resource is created by this project or audit.
`Flask-Limiter` uses a moving window: five attempts per normalized account and 30
per direct peer address per minute, counting successes too. Counters are shared
across Gunicorn workers through Redis. Backend errors deny login with 503; limits
return 429/Retry-After. Development memory storage is process-local only.

Tests force in-memory Flask SQL and permit scratch SQLite only under
`.test-artifacts`. Process-wide guards block other SQLite access, non-SQLite
SQLAlchemy connections before native driver connect, and Python socket connects.
Each test module is independently checked with inherited local/cloud URLs.
Install `requirements-test.txt` for the in-process Redis emulator tests; it is
excluded from the runtime artifact. See the handoff for guard limitations.
