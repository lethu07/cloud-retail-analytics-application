# Final Group Project: Data Science, Analytics & AI Using Cloud Computing

## Team Members

- Thu Le 
- Member 2 
- Member 3 

## Application URL

**Deployed Application:** To be updated

## Project Overview

The goal of this project is to build a cloud-based retail analytics application that helps businesses better understand their customers and shopping behavior.

## Dataset

This project uses the **Complete Retail Journey Sample Dataset**.

The dataset contains approximately 400 households and two years of anonymized retail transaction data from AnalyticsIQ.

For this project, we use only the last seven days of transaction data from August - December.

### Main Data Files

| File | Description |
|---|---|
| `400_household.csv` | Household demographics and loyalty information |
| `400_transactions.csv` | Transaction dates, basket numbers, spending, products, and quantities |
| `400_products.csv` | Product information, departments, commodities, and brand types |

### Current System Flow
```text
Filtered Retail CSVs (Last 7 days of Aug–Dec)
       │
       ▼
Azure SQL Database (`dbo.households`, `dbo.transactions`, `dbo.products`)
       │
       ▼
Flask Web Application (`src/app.py`) ──► User Auth, HSHD_10 View, Search, & CSV Upload
       │
       ▼
[Next Steps: ]
```

## Project Requirements

### Requirement 1: Machine Learning Overview and Customer Lifetime Value (CLV)

#### 1. Linear Regression

Linear Regression is a supervised learning model that predicts a numerical value by finding the relationship between input variables and an output. It is simple to understand and useful for identifying how different factors affect customer spending.

#### 2. Random Forest

Random Forest is a machine learning model that combines multiple decision trees to make predictions. It can identify complex relationships between customer information and spending behavior. It also helps reduce overfitting compared to using a single decision tree.

#### 3. Gradient Boosting

Gradient Boosting builds decision trees one at a time. Each new tree tries to correct the errors made by the previous trees. It can provide accurate predictions but may require more tuning to achieve good results.

#### Selected Model for predicting CLV: Random Forest Regression

**Question:** How can we predict which customers are likely to generate the most long-term revenue?

We selected Random Forest Regression.

We can use customer information and shopping history to predict future spending. Some useful features include:

- Total amount spent
- Number of transactions
- Average spending per transaction
- Number of products purchased
- Shopping frequency
- Household demographics
- Loyalty membership information

The model will learn patterns from historical shopping behavior and estimate how much a customer may spend in the future.

**Why Random Forest?**

Random Forest can handle different types of customer information and identify relationships that may not be linear. It also works well with numerical and categorical features after appropriate preprocessing.

Since customer shopping behavior can depend on several factors, Random Forest is a suitable choice for finding patterns and predicting future customer spending.

### Requirement 2: Web Server Setup

- Built a Flask web application (`src/app.py`) deployed on Azure App Service.
- Implemented secure user registration and account information (`username`, `email`, hashed `password`), login, and logout using Flask sessions and `werkzeug.security`.

### Requirement 3: Datastore and Data Loading

- Created Azure SQL Database and loaded the three core datasets (`400_households.csv`, `400_products.csv`, and `filtered_transactions.csv` filtered via `src/transaction_initial_filter.py` to the last 7 days of August–December).
- Created the `/hshd10` route (`src/templates/hshd10.html`) that joins all three tables on `HSHD_NUM` and `PRODUCT_NUM` and sorts results by `HSHD_NUM → BASKET_NUM → DATE → PRODUCT_NUM → DEPARTMENT → COMMODITY`.

### Requirement 4: Household Data Search

- Built an interactive search at `/search_hshd` (`src/templates/search_hshd.html`).
- Allows users to input any `HSHD_NUM`, executes SQL join, and renders the sorted results.

### Requirement 5: Data Upload Application

- Built a data upload at `/upload` (`src/templates/upload_r5.html`).
- Accepts new CSV files for `Households`, `Transactions`, and `Products`, cleans column whitespace and null values with Pandas, and updates (replaces) the cloud database tables.
- Confirms successful uploads via flash notifications and allows users to query the updated data using Requirement 4 search page.

## Phase 2: validated retail ingestion and local verification

The earlier cloud descriptions document the team's intended setup. Phase 2 has
not accessed Azure, deployed, or verified a live cloud application. Local tests
use SQLite and the original CSVs; the deployment workflow is unchanged.

### Run locally

Use Python 3.11+ with `hashlib.scrypt` available. On this Mac, the working
interpreter is `/opt/homebrew/bin/python3.12`; the system Python 3.9 lacks scrypt.
From the repository root:

```sh
/opt/homebrew/bin/python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export DATABASE_URL="sqlite:///$(pwd)/instance/users.db"
export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
python -m src.upload_initial_data
python -m flask --app src.app run --host 127.0.0.1 --port 5000
```

Open http://127.0.0.1:5000 and register an account. Ordinary signed-in users can
search households. To authorize replacement, stop the server, set
`export RETAIL_ADMIN_USERS="your-existing-username"`, and restart it. The list is
comma-separated, case-sensitive, and empty by default. Register the intended
administrator account before enabling its username. Never point local tests at
Azure. Set a stable, strong `SECRET_KEY` in deployment; without one, a random
process-local key is used and sessions will not persist across processes/restarts.

The loader validates before opening a database connection. It defaults to the
three original files under `The_Complete_Retail_Journey_Sample/`; use `--data-dir`
to specify another directory. `--database-url` overrides `DATABASE_URL`.
The default local database is `instance/users.db`. The loader does not create or
alter the authentication table; Flask initializes that table on startup.

For validation and counts without loading any database:

```sh
python -m src.transaction_initial_filter
```

Optional `--output NEW_FILE.csv` exports normalized, eligible transactions and
refuses to overwrite any existing file. Original datasets are never modified.

### Validation contract

`src/retail_data.py` is shared by the command-line loader, filter/export script,
and web upload. It trims headers and values, recognizes padded null markers,
requires exactly the documented column sets, and validates every transaction,
including those outside the permitted windows. Unknown demographics remain SQL
NULL, displayed as unknown by the household pages. Missing demographics do not
mean zero children or zero household size. Spending is decimal money with at
most two fractional digits; quantities remain signed integers.

Identifiers are canonical zero-padded digit strings: household IDs have a minimum
width of four, and product/basket IDs a minimum width of eight. Thus `10`, `0010`,
and whitespace-padded `0010` resolve to the same household. Numeric values are
limited to signed BIGINT's nonnegative range; identifiers are sorted numerically.
Surplus leading zeros normalize to this canonical representation.

Dates must be original `DD-MMM-YY` or strict ISO `YYYY-MM-DD`, valid calendar dates,
and agree with `YEAR`. Eligible dates are August 25–31, September 24–30, October
25–31, November 24–30, and December 25–31 in every represented year.

Household and product IDs must be unique. Transaction foreign keys must exist.
Each basket must have one household/date/region identity; each basket/product
pair must be unique. Invalid records cause the entire replacement to fail, rather
than being silently removed. Counts distinguish original parsed records, eligible
accepted records, valid date-excluded records, and rejected records. Accepted
means validated for loading, not committed when any validation error exists.
CSV-level errors can stop parsing early; counts then cover only parsed records.
The UI displays up to 20 detailed errors plus the remaining error count.

### Database and upload behavior

`src/retail_store.py` uses explicit identifier strings, DATE, NUMERIC(14,2), integer,
and categorical string columns. New databases have primary/foreign keys, date and
year checks, and household/date and product indexes. SQLite foreign-key enforcement
is enabled. The date CHECK prevents out-of-window inserts, and household queries
also apply the shared SQL date predicate. Future analytics should reuse
`eligible_predicate` and these constrained tables.

Replacement validates all three files first, then deletes/reloads retail contents
inside one transaction. No `to_sql(..., if_exists="replace")` or user-table
replacement occurs. Any insertion failure rolls back all retail changes. SQL
Server replacements acquire a transaction-owned application lock; SQLite uses its
normal transactional writer locking. New table creation precedes data replacement;
a failed first load may leave empty typed tables, but no partial dataset is committed.

Existing legacy/untyped retail tables are refused with an explicit migration
message. Phase 2 intentionally does not silently drop cloud tables, change their
schema, or migrate Azure data. A backed-up, reviewed migration is required before
loading the existing Azure database. Readers with unusual isolation such as SQL
Server READ UNCOMMITTED must not be used for coherent analytics during replacement.

Only configured administrator usernames can access upload. Upload forms carry a
session-bound CSRF token. A full replacement requires all three `.csv` files and
is limited to 200 MiB per request. Database failures produce safe messages; empty
search results remain distinct from query failures. Registration/login/logout and
the existing household pages remain in place.

### Automated local acceptance tests

```sh
python -B -m unittest discover -s tests -v
python -m pip check
```

Tests force an in-memory SQLite URL for Flask, use temporary SQLite files under
`.test-artifacts/`, exercise the actual initial-loader CLI and original-file web
upload, and hash the original CSVs to check they remain unchanged. The complete
original CSV set is required; the full acceptance test fails rather than skipping
if the files are missing. The original dataset, local databases, virtual environment,
and test artifacts remain ignored; `tests/` can now be tracked by Git.

Expected baseline: 922,008 original line items, 84,609 accepted, 837,399 excluded,
zero rejected, 400 households, 67,284 products, 347 active households, 24,927 active
products, 8,238 baskets, net spending 318,336.86, net units 108,513, 68 observed dates,
and zero unmatched foreign keys. Household 10: 137 rows (61 in 2018, 76 in 2019),
16 baskets, and net spending 738.13.

Azure compatibility is checked by compiling SQL Server DDL and household SQL only.
Live ODBC connectivity, Azure permissions, legacy-schema migration, resource limits,
concurrent-reader behavior, deployment startup, and cloud end-to-end behavior remain
unverified. Validation runs synchronously and retains eligible records/key maps in
memory; measure cloud worker memory and request timeout limits before enabling the
full original-file upload. SQLite NUMERIC storage has floating-point aggregation
limits; Azure NUMERIC is the production monetary type, and the supplied baseline
is checked to cents locally. Dashboard, basket recommendations, churn, CLV training,
and forecasting are outside Phase 2.

## Phase 3: interactive analytics dashboard

After signing in, open **Analytics Dashboard** in the navigation, or visit
http://127.0.0.1:5000/dashboard after restarting Flask. Install the updated
requirements first (`python -m pip install -r requirements.txt`); Plotly 6.x is the
only additional runtime dependency. No separate Dash server or external chart CDN
is used. The existing application, authentication, upload workflow, and deployment
workflow are preserved.

### Dashboard features and definitions

- Six cards: signed net spending, distinct baskets, active households, average net
  basket value, signed net units, and distinct products. Transaction line-item
  count and observed date coverage are shown separately.
- Six filters: year, month, region, department, commodity, and loyalty membership.
  Select any combination and click **Apply filters / refresh data**; **Reset all**
  restores the eligible dataset. Options come from the current database, and stale
  or invalid selections produce a safe reset message.
- Eight interactive Plotly charts: monthly spending comparison, department
  performance, top 10 commodities, loyalty spending, loyalty purchase frequency,
  national/private-label spending, regional behavior, and income-category spending.
  Hover details include distinct baskets, active households, net units, average
  basket value, and frequency where relevant. Each chart has a data table.
- Business findings and recommendations are calculated from the same filtered
  observations. Group sizes and unknown income remain visible. Recommendations
  describe opportunities to investigate; membership correlations are not causal
  claims and brand comparisons do not imply profit margins.
- Responsive desktop/mobile layout, keyboard-accessible filters, safe empty/error
  states, and local delivery of the installed Plotly JavaScript bundle.

`src/analytics.py` performs one read-only joined SELECT with the mandatory date
predicate. Options, selected records, cards, grouped charts, and insights derive
from that same read. Each request reads the database anew, with no analytics cache;
HTML responses use `Cache-Control: private, no-store`. Successful CSV replacements
are reflected on the next dashboard refresh/filter request. An already open page
is a snapshot and does not poll for background uploads.

Every result is labeled as **sampled observation windows**, never full-month or
full-year sales: August 25–31, September 24–30, October 25–31, November 24–30, and
December 25–31 in available years. The dashboard does not assume a currency.
Unknown demographics and signed values are retained. Unobserved windows are not
filled with zero; a measured zero with transaction records remains zero.

Average basket value = net spending from matching line items / distinct matching
baskets. Department/commodity filters may select only part of a basket, so this
is not always its full checkout value. Frequency = distinct matching baskets /
active households in that group and selection; it is not annualized. Shared
baskets can occur in multiple category/brand groups, so group basket counts should
not be added to recover the global count. Monetary arithmetic uses Decimal through
aggregation; conversion to floating-point is limited to chart coordinates.

### Dashboard baseline and tests

The unfiltered current local database and isolated original-data acceptance test
both match: 84,609 line items, spending 318,336.86, 8,238 baskets, 347 active
households, basket value 38.64, 108,513 net units, and 24,927 products.

Computed sampled-window findings include FOOD spending of 257,100.25, GROCERY
STAPLE spending of 66,423.37, EAST spending of 93,221.82, member/nonmember frequency
of 24.35/21.91 baskets per active household, and national/private-label spending of
226,135.95/92,200.91. Income is unknown for 50 active households; their spending of
38,038.79 remains included. These describe the provided sample, not the retailer's
full-year business.

Run the entire suite, including the existing ingestion/search/upload tests:

```sh
python -B -m unittest discover -s tests -v
```

`tests/test_analytics.py` covers baseline reconciliation, all filters individually
and combined, signed values, unknown income, group reconciliation, frequency,
shared baskets, empty datasets/selections, invalid filters, mandatory-date defense,
missing-window gaps, chart ranking, authentication, label escaping, safe database
errors, and fresh results after actual CSV replacement. SQL Server query compilation
is tested without connecting to Azure. The browser was also checked at 1440×1100
and 390×844 using an isolated local preview database, with all eight charts
rendering, working year/month filtering, and no JavaScript errors or page overflow.

Validation and dashboard aggregation remain synchronous and in memory; cloud
worker memory/latency should be measured before deployment. The dashboard itself
makes no writes and no cloud access has been performed. Existing Azure schema
migration and deployment prerequisites described in Phase 2 still apply.
