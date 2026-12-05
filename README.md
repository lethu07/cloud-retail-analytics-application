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

## Phase 4: market basket analysis

Sign in and open **Basket Analysis**, or visit
http://127.0.0.1:5000/basket-analysis after restarting Flask. This feature reuses
Plotly, the existing authenticated app, and the current typed retail datastore.
No new runtime dependency, cloud connection, or canonical-data update is required.

### Population and algorithm

The read-only query joins transactions to products and always applies the shared
August–December last-seven-days predicate. Year, month, region and department
filters select matching line items. The analytical purchase policy then retains
only **SPEND > 0 and UNITS > 0**. This intentionally excludes nonpositive entries,
which may be returns, free items or adjustments; those entries remain untouched
in the canonical transaction table and in the signed-spending dashboard.

`BASKET_NUM` is the basket identifier, relying on ingestion's household/date/region
identity validation. Each basket becomes a set of commodity names (default) or
product IDs. Quantities, duplicate products, and multiple products within the same
commodity never multiply an item's basket presence.

Let N be all baskets represented after the population filters and positive-purchase
policy, **including single-item baskets**. Let n(A), n(B), and n(A∩B) be individual
and co-purchase basket counts:

- Antecedent support = n(A)/N; consequent support = n(B)/N.
- Joint support = n(A∩B)/N.
- Confidence(A → B) = n(A∩B)/n(A).
- Lift(A → B) = N × n(A∩B)/(n(A) × n(B)).

Both directions are evaluated separately: confidence can differ, while joint
support and lift are symmetric. These are observational purchase associations,
not causal effects or proof that two categories are complementary.

Sparse set/pair counting avoids a dense basket-by-product matrix. An item is
pruned from candidate pair generation if its marginal count is below
`max(min_count, ceil(min_support × N))`: this is lossless because a pair cannot be
more frequent than either member. All eligible baskets, individual frequencies,
and multi-item KPIs are retained regardless of this pruning. A workload guard
refuses requests needing over 2,000,000 candidate pair visits and asks for narrower
filters/higher thresholds; it never silently truncates the mined population.

### Controls and presentation

Defaults are joint support **0.01 (1%)**, confidence **0.30 (30%)**, lift **1.20**,
minimum co-purchases **50**, and **25 displayed rules**. All controls are adjustable,
and reset restores defaults. Rules are ranked by lift, confidence, co-purchase
count, then item names; display limits never alter the number of qualifying rules.

The page includes eligible/multi-item basket counts, distinct items and qualifying
rules, all item supports/counts in the rule table, a frequent-pair bar chart,
support/confidence scatter colored by lift, and a co-purchase heatmap. Charts use
the displayed qualifying rules; the bar deduplicates reciprocal pairs, while the
heatmap uses the top 10 participating items by frequency. Heatmap diagonals show
individual item counts, off-diagonals show raw co-purchase counts.

Business recommendations use qualifying rules plus an additional evidence floor:
30 co-purchases, 0.5% joint support, 20% confidence and lift > 1. At most four are
shown, avoiding duplicate reciprocal pairs and repeated antecedents. These floors
are exploratory safeguards, not significance tests. Suggested placement, cart,
bundle and inventory trials require comparable-window evaluation; no uplift,
margin or causality is inferred. No recommendations are fabricated when evidence
is absent. Product-level labels are identifiers because product names are absent.

Every request reads fresh data, so successful CSV replacements are reflected on
the next page refresh. HTML uses private/no-store caching. Invalid filters, empty
populations, no qualifying rules, and database failures have separate safe states.
Department filters change the represented basket population and select partial
baskets; the page explicitly describes the recalculated denominator.

### Original-data verification

Independent raw-CSV set construction and the database implementation agree:

| Measure | Commodity level | Product level |
|---|---:|---:|
| Eligible positive-purchase baskets | 8,201 | 8,201 |
| Multi-item baskets | 6,553 | 7,048 |
| Single-item baskets | 1,648 | 1,153 |
| Distinct positive-purchase items | 42 | 24,877 |
| Qualifying rules at defaults | 191 | 0 |

Of 84,609 canonical sampled-window line items, 84,233 enter the positive-purchase
view and 376 are excluded. Of 8,238 canonical baskets, 37 have no remaining
positive purchases. The 495 difference between multi-product and multi-commodity
basket counts arises when multiple products belong to one commodity. The earlier
inspection's 8,201 positive baskets / 7,048 multi-product baskets match exactly;
its 7,064 multi-line canonical baskets did not apply the positive-purchase policy.
The canonical dashboard's 24,927 products include 50 products absent from positive
purchases. Nothing has been deleted or reclassified in the original data.

At defaults N=8,201 makes the effective minimum joint count 83. The highest-lift
commodity rule is BULK PRODUCTS → DELI: 133 co-purchases, 1.62% joint support,
63.33% confidence, lift 5.349. CANNED GOODS → DRY GOODS has 556 co-purchases, 6.78%
joint support, 44.91% confidence and lift 2.807. Product mode is available but its
more fragmented items produce no rules at these conservative defaults; the page
reports this instead of inventing associations.

Run the new and existing tests together:

```sh
python -B -m unittest discover -s tests -v
```

`tests/test_basket_analysis.py` covers hand-calculated formulas, directionality,
deduplication, singleton denominators, positive-purchase policy, inclusive
thresholds, workload limits, combined filters, authentication, date defenses,
empty/no-rule states, and fresh results after actual CSV upload. Its independent
original-CSV reader verifies counts at both item levels and separately computes
the top 10 rules' intersections and formulas. All database tests are isolated
SQLite tests. Live Azure behavior remains unverified; pairwise mining does not
implement higher-order itemsets, multiple-testing correction, causal inference,
customer churn, CLV prediction or forecasting.

Verification completed locally: all 58 tests (41 existing + 17 new) passed in
60.195 seconds. After the mobile heatmap readability adjustment, all 17 basket
tests passed again in 14.752 seconds. Desktop (1440×1100) and mobile (390×844)
Chrome checks verified three interactive charts, year/month filters, product mode,
and contained table/heatmap scrolling without JavaScript errors or page overflow.

## Phase 5: customer disengagement risk

Sign in and open **Customer Churn Analysis**, or visit
http://127.0.0.1:5000/customer-churn after restarting Flask. This is a transparent
modified RFM-style heuristic over sampled observation windows. It does not train a
classifier, invent churn labels, predict a churn probability, forecast revenue, or
implement operational CLV. Existing dashboards, basket analysis, authentication,
data replacement and deployment configuration are preserved.

### Comparable coverage and behavioral features

The source is one read-only household/transaction outer join using the shared
mandatory August–December last-seven-days predicate. Every source household is
retained, including households with no eligible transactions. A new request reads
fresh data after successful CSV replacement; the page does not poll in the
background. No stored scores or canonical records are modified.

The latest two eligible years are selected by default; earlier baseline/later
comparison years can be chosen from available data. For each month, only
**day-of-month values observed in BOTH selected years** are compared. Months with
no shared dates are excluded. The original comparison uses August 25–31,
September 24–30, October 25–31, November 24–30 and December 26–31: five windows and
34 observed dates per year. December 25 has no source transactions in either year
and is not treated as confirmed inactivity. Transaction dates are a coverage proxy,
not a verified store-opening calendar. Shared coverage is derived globally before
loyalty/risk/household filtering so those filters never move the observation dates.

Activity and purchase frequency require at least one line with **SPEND > 0 AND
UNITS > 0** in a basket/window. Baskets are distinct; multiple product lines do not
multiply frequency. Net spending separately retains all signed lines on matched
dates, including returns, adjustments and nonpositive quantities. There is no
assumed currency. Missing demographics remain unknown.

Each household has previous/current spending, distinct purchase baskets, active
windows, spending and frequency percentage changes, active-window change, the last
positive-purchase date/window within the comparable periods, and the number of
trailing CURRENT comparable monthly windows without a recorded positive purchase.
Trailing gaps never count excluded calendar days, unobserved months or elapsed
time since the execution date. The last comparable purchase may be in the baseline
year when no current purchase is recorded.

Canonical diagnostics use all eligible transactions in the chosen years. Activity
diagnostics use positive purchases on shared dates. These are shown separately.
Segments distinguish repeat, previous-only, current-only, never observed anywhere
in the eligible dataset, and other households without comparable positive
purchases. The latter can arise from signed-only records or activity outside the
selected comparison. Current-only means newly observed here, not necessarily a new
customer; neither new nor never-observed households is automatically high risk.

### Explainable score and eligibility

For each positive baseline feature x and current value y, the decline component is
`100 × clip((x − y) / x, 0, 1)`. This is used for purchase-basket frequency F,
signed net spending S, and active-window count W. Improvements contribute zero.
Spending percentage change is `(current − previous) / previous × 100` only when
previous net spending is positive; zero/negative baselines are undefined, rather
than divided by zero or interpreted as growth/decline.

Sampled-window inactivity I is `100 × trailing_current_windows / matched_windows`,
clipped to 0–100. The fixed documented weights are:

```text
Risk = 0.35 F + 0.30 S + 0.20 W + 0.15 I
```

Frequency/spending carry more weight as direct behavior signals; active breadth
and trailing gaps add context. These are chosen heuristics, not learned effects.
The score is rounded to two decimals before applying adjustable category cutoffs:
Low < 30, Medium 30 to < 60, High ≥ 60 by default.

Scoring requires two comparable monthly windows, at least two baseline positive
purchase baskets across at least two active windows, and positive baseline net
spending. This conservative minimum avoids scoring one-off baseline shopping as
established engagement. Insufficient comparisons/no positive baseline are Not
Scored; thin or zero/negative-spending baselines are Insufficient History.
Undefined components are visible and weights are not redistributed. The category
reason is displayed for each household. Categories are not confirmed churn labels.

Sensitivity shifts both chosen cutoffs down/up by 10 points (bounded so
0 ≤ medium < high ≤ 100) while keeping scores/weights fixed. It uses the selected
loyalty/household cohort BEFORE risk-category filtering, avoiding sensitivity
counts conditioned on the original category selection.

### Interface and recommendations

Seven KPI cards show comparable baseline households, repeat households, High,
Medium, Low, observed repeat-household rate and previous-period spending of High
households. The last amount is **historical spending, not predicted revenue loss**.
Year choices define coverage and features. Loyalty, risk category and exact
household ID filter the scored population afterward and affect cards/charts.
Repeat rate is repeat / baseline within the displayed cohort. The canonical audit
is global before cohort filters. Reset restores defaults; invalid filters and
insufficient comparison/empty selections have safe, distinct states.

Six Plotly charts show risk categories, previous/current spending, previous/current
basket frequency, score bins including score 100, matched-window shopping activity,
and risk by loyalty. Colors consistently distinguish High from unscored history;
score-chart markers reflect the selected cutoffs. Group sizes and overlapping
scatter points should be considered when interpreting these descriptive charts.

The household table includes all features, four component scores, reasons, loyalty,
expandable demographics and evidence-backed suggested actions. Search and numeric
sorting operate on the table only and do not silently change chart/KPI populations.
The table scrolls within its panel on narrow screens.

Recommendations describe trials, not proven effects: personalized re-engagement
for eligible High households; relevant shopping incentives for frequency decline;
value-oriented investigation for spending decline; loyalty rewards/monitoring for
stable observations; onboarding for current-only households; and collection of
more history for unscored households. Every row includes the actual basket,
spending and active-window evidence. No absence of sampled purchases is presented
as confirmed churn.

### Original-data results and verification

Independent original-CSV parsing and isolated SQLite tests reproduce:
335 canonical baseline households, 336 current households, 324 repeat, 11
previous-only, 12 current-only, and 53 of 400 never observed in the eligible subset.
Repeat rate is 324/335 = 96.72%. Positive-purchase membership counts happen to match
these canonical counts exactly, although nonpositive records/baskets are excluded
from activity frequency; signed spending is preserved.

At the default formula/eligibility/cutoffs, 325 households are scored: 284 Low,
34 Medium and 7 High. Ten have Insufficient History; 65 are Not Scored (12
current-only and 53 never observed). High households' previous-period net spending
is 2,248.16, strictly a historical association. Only seven High households exist;
the requested top-ten report is not padded with lower-risk households.

| Household | Score | Previous → current baskets | Previous → current net spending | Active windows | Trailing current gaps |
|---|---:|---:|---:|---:|---:|
| 4879 | 100.00 | 6 → 0 | 917.65 → 0.00 | 5 → 0 | 5 |
| 0812 | 100.00 | 9 → 0 | 323.40 → 0.00 | 5 → 0 | 5 |
| 1358 | 100.00 | 6 → 0 | 61.08 → 0.00 | 3 → 0 | 5 |
| 2337 | 100.00 | 2 → 0 | 27.70 → 0.00 | 2 → 0 | 5 |
| 4851 | 64.38 | 2 → 1 | 195.94 → 13.83 | 2 → 1 | 3 |
| 3274 | 64.35 | 8 → 2 | 291.60 → 76.74 | 4 → 2 | 2 |
| 0196 | 63.53 | 4 → 1 | 430.79 → 110.86 | 4 → 1 | 0 |

| Medium / High cutoffs | Low | Medium | High | Unscored |
|---|---:|---:|---:|---:|
| 20 / 50 | 254 | 62 | 9 | 75 |
| 30 / 60 | 284 | 34 | 7 | 75 |
| 40 / 70 | 306 | 15 | 4 | 75 |

Run all existing and new tests:

```sh
python -B -m unittest discover -s tests -v
```

`tests/test_churn_analysis.py` covers hand-computed risk math, threshold boundaries,
component clipping, zero/negative baselines, zero-spend/quantity policy, new and
never-observed households, matched-date coverage, missing windows, later uploaded
years, authentication/filters, safe errors, recommendations, threshold sensitivity,
chart cutoffs/bins, and recomputation after actual CSV replacement. Its independent
CSV reader checks original household sets and every previous/current spending,
basket and active-window feature. SQL Server query compilation is checked without
cloud access. Existing original-file hash checks remain in the combined suite.

Limitations: only two original comparable years and sparse sampled days; coverage
is inferred from transactions rather than a verified observation calendar; small
household histories, arbitrary eligibility/weights/cutoffs and multiple possible
confounders. Scores need review and threshold calibration against real outcomes
before operational use. No supervised labels, causal retention effects, forecast
or revenue-loss claims are available. Large future uploads still require worker
memory/latency evaluation. Live Azure behavior remains unverified.

Final Phase 5 verification: all 75 tests (58 existing + 17 churn tests) passed in
75.696 seconds. Chrome checks at 1440×1100 and 390×844 verified six charts,
400 household rows, complete scored-household histogram counts, selected cutoff
markers, table search/numeric sorting and risk/household/threshold filters. No
JavaScript errors or page overflow occurred. Original CSV hashes remain unchanged
in the integrated acceptance suite. No Azure connection or deployment was made.

## Phase 6: external calendar integration and demand prediction

Sign in and open **Demand Forecasting**, or visit
http://127.0.0.1:5000/demand-forecasting after restarting Flask. Install updated
requirements first (`python -m pip install -r requirements.txt`): scikit-learn is
the added runtime dependency. Existing application features and deployment
configuration remain in place. The page produces **historical holdout predictions,
not actual future forecasts or automatic inventory orders**.

### Genuine external source and provenance

Source: **Nager.Date public holiday API v3**, country US. Retrieval method: HTTPS
GET of `https://date.nager.at/api/v3/PublicHolidays/{year}/US`, decoding the JSON
response. The provider's current general documentation is
https://nagerholidays.com/api; the legacy v3 URLs below were independently verified
with successful actual requests. Federal holiday families follow the named US
schedule (see https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/).

Actual retrieval evidence, all on December 5, 2026 UTC:

| Requested year | Retrieved UTC time | Canonical JSON payload SHA-256 |
|---|---|---|
| 2017 | 22:22:14.181681 | bfec9453cfec4ee261cc437b2871bac5503f5152d88ce75883efb5c9cfb005a1 |
| 2018 | 22:22:14.295873 | b28ab18650718394ff1580e4924a19eaca8f8849bb27ce5debafa3a5dd86d607 |
| 2019 | 22:22:14.382292 | 61c12c98c2043a90b0380f5b68ff703c9eab375431a081bc7ea544c083c35f3d |
| 2020 | 22:22:14.468022 | b26846a73b6db062e1d64cd064df56c4e67a2c537a0591040636c597791f1571 |

The exact source URL is the year-substituted endpoint above. Initial retrievals
produced 10 distinct federal holiday date/name pairs per year (40 across the four
years), after excluding non-federal families and merging duplicate source types.
Hashes use the complete parsed response serialized with sorted keys and compact
separators, rather than raw HTTP whitespace. Raw responses, source names/URLs,
request years, retrieval method/time and hashes
are cached under `.cache/holiday-calendar/US-{year}.json`. These public external
cache files are ignored by Git; original retail datasets are not changed.

`date` is the provider date; `localName` is the US holiday name; `name` is its
English name; `countryCode` must be US; `types` contains source classifications.
Names select federal families, including Columbus Day even where the API's
regional/public and national/bank records differ. Good Friday, Lincoln's Birthday,
Truman Day and Indigenous Peoples' Day are not inserted as federal holidays.
Provider `global` is not interpreted as a federal-government flag. Dates are
never generated, shifted, or inferred locally.

The API returns **observed schedule dates where applicable**, used consistently:
Veterans Day is returned as 2018-11-12 and 2019-11-11. The app does not separately
invent actual-date duplicates. It does not infer any local retail closure.
Retrieved schedules reconstruct historical calendars, not an archived API response
published before each historical prediction date.

| Relevant federal holiday | 2018 provider date | 2019 provider date |
|---|---|---|
| Independence Day | 2018-07-04 | 2019-07-04 |
| Labor Day | 2018-09-03 | 2019-09-02 |
| Columbus Day | 2018-10-08 | 2019-10-14 |
| Veterans Day | 2018-11-12 | 2019-11-11 |
| Thanksgiving Day | 2018-11-22 | 2019-11-28 |
| Christmas Day | 2018-12-25 | 2019-12-25 |
| Next New Year's Day for December features | 2019-01-01 | 2020-01-01 |

Validated caches are preferred for 90 days. On a refresh/service failure, a valid
older cache is used with an explicit fallback status. Without a validated calendar
for every required year, holiday features, holiday summaries and the holiday
model are withheld; ordinary-calendar and baseline models can still run. No
invented calendar substitutes are supplied. Adjacent years are retrieved to
bracket dates at year boundaries; additional uploaded years drive requests through
the same endpoint. Runtime calendars are independent of the frozen test fixture.

### Retail aggregation and features

One read-only joined query uses the mandatory eligible-date predicate. Region and
department filters select actual matching transaction records. Daily aggregation
sums signed recorded units (primary target) and signed spending (optional target),
retaining only observed dates. A category/date without matching records has no
observation, rather than a synthesized zero. Existing canonical data is untouched.

Original baseline: **84,609 records, 68 dates, 108,513 net units, 318,336.86 net
spending**. Each of 2018 and 2019 has 34 observed eligible dates. December 25 is
absent in both years; neither Christmas demand nor excluded months are filled,
interpolated, trained on or predicted. Calendar holiday dates outside the retail
windows are allowed as exogenous schedule information; excluded retail
transactions never enter feature construction, training or evaluation.

Ordinary model features:

- Month, one-hot encoded from the training data.
- Weekday (Monday=0 through Sunday=6), one-hot encoded from training data.
- Position 1–7 within the mandated monthly observation window, standardized using
  training mean/scale. December 26 remains position 2 when December 25 is missing.

Additional external model features:

- Indicator that the purchase date equals a provider holiday date.
- Calendar days until the next provider holiday and since the previous provider
  holiday, each capped at 30 for the model and standardized on training data.
  Both distances equal zero on a holiday date. Uncapped distances are displayed.

Holiday names and weekend status are displayed but not encoded: names would add
sparse complexity, while weekend duplicates weekday information. All predictors
are date/calendar-known before prediction, with no target lags, test-period demand,
transaction counts or spending predictors. All signed targets and predictions are
retained; predicted net units are not physical stock-order quantities.

### Chronological modeling and actual evaluation

Train on eligible dates in years BEFORE the latest eligible year; hold out the
latest year. Original data therefore trains on **2018 (34 dates)** and tests on
**2019 (34 dates)**. Future uploads use their available years rather than hardcoded
2018/2019 dates. At least 20 training and 7 holdout dates across two years are
required. Insufficient data produces an explicit message, not fabricated metrics.

Models are (A) a scikit-learn DummyRegressor training mean; (B) a Pipeline with
ColumnTransformer categorical encoding, numeric StandardScaler and Ridge; and
(C) the identical Ridge pipeline with the three external features added. Ridge
uses fixed alpha=10, solver=lsqr, tol=1e-8. No hyperparameter tuning or holdout
selection/tuning was performed. Every preprocessing fit and regression fit uses
training rows only. Every model is scored on the same holdout observations.

MAE = mean absolute error. RMSE = square root of mean squared error. WAPE =
100 × sum(abs(actual-prediction)) / sum(abs(actual)); WAPE is undefined when the
denominator is zero. Absolute targets in the denominator safely handle signed
values. Improvement percentages use reduction in MAE relative to the named
reference, and are undefined for a zero reference error; these are not
classification accuracy metrics.

Actual original-data daily net-unit holdout results:

| Model | MAE | RMSE | WAPE | MAE improvement vs mean |
|---|---:|---:|---:|---:|
| Training mean | 390.62 | 472.76 | 24.02% | 0.00% |
| Calendar Ridge | 340.86 | 421.30 | 20.96% | 12.74% |
| Calendar + holiday Ridge | 329.35 | 407.66 | 20.25% | 15.69% |

Adding holiday features improves MAE by **3.38%** versus calendar-only Ridge in
this one holdout. This modest descriptive result is not a validated causal holiday
effect or an operational forecasting guarantee. There are **zero observed holiday
dates in training** and only one in testing, so the holiday-day indicator has no
learnable training effect; improvements rely on proximity and other calendar
structure. Additional years and chronological validation are needed.

| Holiday proximity group | Observed dates | Mean net units | Interpretation |
|---|---:|---:|---|
| Provider holiday date | 1 | 565.00 | Insufficient observations |
| Within 3 days, excluding holiday dates | 22 | 1,699.14 | Exploratory/confounded |
| Other eligible dates | 45 | 1,568.16 | Exploratory/confounded |

The single holiday observation is Thanksgiving, 2019-11-28. These groups mix
weekdays, months and years and cannot establish causal demand effects or store
closures. No Christmas Day target is observed or estimated. Recommendations tie
these findings to additional inventory, availability, promotion and staffing
validation, rather than automatically applying predictions to operations.

### Page and tests

The authenticated page includes source/retrieval status and provenance, joined
calendar data, signed totals, train/test coverage, three MAE cards, model comparison
and errors, actual/predicted markers, residuals, holiday groups, external calendar
records, date-level holdout results and generated recommendations. Markers and
categorical date axes avoid drawing a continuous series through excluded months.
Filters update all models/figures from the current database; HTML is private/no-store.

Run the complete suite:

```sh
python -B -m unittest discover -s tests -v
```

`tests/test_forecasting.py` mocks external requests for deterministic tests;
`tests/holiday_fixtures.py` freezes genuine returned federal record fields from the
retrievals above. Tests cover fetching, validated/fallback/corrupt caches, observed
dates, joins, Christmas absence, date defense, chronological splitting, training-only
preprocessing, explicit feature allowlisting, altered holdout targets leaving
predictions unchanged, formulas, identical holdouts, signed/empty/insufficient
cases, new years, authentication/filters, safe source failure and actual CSV
replacement. Original-data tests check the 68 dates, 108,513 units and computed
metrics against the same genuine frozen calendar. Actual external retrieval was
separately executed successfully; mocks are never represented as live retrieval.

Remaining limitations: only 34 original training dates and one holdout year; no
training holiday-day observations, one holdout holiday day, no store-hours calendar,
third-party source/version availability, possible historical-calendar revisions,
confounded holiday groups and no uncertainty intervals. Original observations do
not establish continuous yearly demand. Collect more comparable history and
validate multiple chronological holdouts before operational inventory, holiday
promotion or staffing use. No operational CLV, Azure access or deployment is added.

Phase 6 verification completed: all 93 tests (75 existing + 18 forecasting tests)
passed in 89.185 seconds. After mobile chart readability adjustments, all 18
forecasting tests passed again in 12.372 seconds. Desktop (1440×1100) and mobile
(390×844) Chrome checks verified four charts, source status, 34 date-level holdout
rows and target/region/department controls, without JavaScript errors or page
overflow. Live retrieval and deterministic mock tests were verified separately.
Original CSV hashes remained unchanged in the integrated acceptance suite.
