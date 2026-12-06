# Phase 7 final integration audit

Audit date: December 5, 2026. Scope: local source, original data, isolated SQLite tests, browser checks, and deployment preparation. No Azure resources were accessed, no deployment/push/merge was performed, and no cloud costs were incurred. Cloud functionality is **not verified**.

## Requirement-by-requirement assessment

| Requirement | Implementation and supporting paths | Local evidence / remaining grading risk | Points |
|---|---|---|---|
| 1. ML overview and CLV model selection | README.md, Requirement 1: Linear Regression, Random Forest, Gradient Boosting; Random Forest Regression selected for future customer spending | Combined section is 182 words. Restricted windows cannot establish full lifetime value or profitability. An operational CLV model is deliberately not added. | 1/1 |
| 2. Internet-accessible application with username, password, email | src/app.py; src/configuration.py; src/templates/index.html | Registration/login/logout and authorization tested locally. Internet accessibility, HTTPS, cloud authentication, and persisted Azure users remain unverified. | 0–2/2 |
| 3. Cloud datastore, three datasets, joined/sorted household 10 | src/retail_data.py; src/retail_store.py; src/app.py; src/templates/hshd10.html | Local baseline has 400 households, 67,284 products, 84,609 eligible transactions; household 10 has 137 rows sorted by HSHD_NUM, BASKET_NUM, DATE, PRODUCT_NUM, DEPARTMENT, COMMODITY. Azure schema/connectivity/import pending; generated MSSQL DDL is not an executed migration. | 0–2/2 |
| 4. Household search | src/app.py; src/templates/search_hshd.html | Valid, absent and invalid household handling tested. Household 10 returns 137 records locally. Cloud search unverified. | 2/2 local |
| 5. CSV upload and database updates | src/app.py; src/retail_data.py; src/retail_store.py; src/templates/upload_r5.html | Administrator-only atomic three-file replacement, validation, counts, preserved accounts and subsequent search tested. Original input: 922,008 transactions; accepted 84,609; date-excluded 837,399; rejected 0. Tests cover refreshing every analytical module after replacement. Large Azure HTTP requests remain a deployment risk; use CLI for initial bulk loading. | 2/2 local |
| 6. Interactive analytics dashboard | src/analytics.py; src/templates/dashboard.html; src/static/dashboard.js; src/static/dashboard.css | Six KPIs, six filters, eight Plotly charts, conditional insights, sampled-window labels and signed values verified locally. Cloud rendering/performance unverified. | 2/2 local |
| 7. Basket analysis and cross-selling | src/basket_analysis.py; src/templates/basket_analysis.html; src/static/basket_analysis.js | 8,201 eligible positive-purchase baskets; 191 commodity rules at defaults. Product mode correctly yields zero default-threshold rules; do not fabricate recommendations. Positive-purchase policy excludes 376 nonpositive records and distinguishes commodity vs product counts. | 2/2 local |
| 8. Churn/disengagement and retention | src/churn_analysis.py; src/templates/customer_churn.html; src/static/customer_churn.js | Comparable-window rule-based risk, explanatory scores, recommendations and sensitivity controls tested. Repeat 324; older-only 11; newer-only 12; never observed 53. These are risk proxies, not confirmed churn or validated churn probabilities. | 2/2 local |
| 9. External data and demand forecasting | src/holiday_calendar.py; src/demand_forecasting.py; src/templates/demand_forecasting.html; src/static/demand_forecasting.js | Genuine Nager.Date public holiday data, source/cache provenance, chronological holdout, three models, diagnostics, filters and recommendations verified locally. Production cache initialization and outbound availability remain pending. | 2/2 extra credit local |

**Estimated capability score: 17/17 if the cloud-dependent requirements are demonstrated successfully. Current conservative locally evidenced score: 13/17; requirements 2–3 cannot earn confirmed cloud credit from source or local tests alone.** Actual grading may depend on the rubric's treatment of partial credit and cloud execution of other pages.

## Verified analytical baselines

All transaction calculations enforce August 25–31, September 24–30, October 25–31, November 24–30 and December 25–31 for each applicable year. Labels describe sampled observation windows. Missing demographics remain Unknown; signed amounts and quantities remain signed except the documented basket positive-purchase policy. No currency denomination is assumed.

| Measure | Result |
|---|---:|
| Eligible transaction rows | 84,609 |
| Net spending | 318,336.86 |
| Distinct composite household/basket keys | 8,238 |
| Active households | 347 |
| Average net basket value | 38.64 |
| Net units | 108,513 |
| Unique purchased products | 24,927 |
| Household 10 rows / baskets / net spending | 137 / 16 / 738.13 |
| Basket-analysis positive baskets / multi-commodity baskets | 8,201 / 6,553 |
| Multi-product baskets | 7,048 |
| Churn low / medium / high / insufficient / not scored | 284 / 34 / 7 / 10 / 65 |
| Comparable-window repeat rate | 96.72% |
| High-risk historical observed spending | 2,248.16 |

Forecasting uses 34 observed daily totals from 2018 to train and 34 from 2019 to evaluate; missing calendar dates are not inserted as zero-sales days. Holiday effects are associations, not causal estimates. Christmas is outside the required December window, so no Christmas-day impact is claimed.

| Model | MAE | RMSE | WAPE |
|---|---:|---:|---:|
| Training mean | 390.6211 | 472.7554 | 24.0217% |
| Calendar | 340.8592 | 421.2968 | 20.9615% |
| Calendar plus holidays | 329.3506 | 407.6644 | 20.2538% |

Holiday features improve MAE by about 3.38% against the calendar model on this holdout. This is a small historical evaluation, not evidence of general long-range forecasting accuracy. It supports staffing/stock planning hypotheses requiring subsequent validation.

## Verification and local recovery incident

The final complete suite passes **107 tests in 104.293 seconds**, including original-data acceptance, the fixed database-isolation regression, upload refresh across modules, configuration, CSRF/session behavior, authorization, empty/insufficient data, source archives and calendar outage behavior. Test log: ignored `.test-artifacts/phase7-final-full-tests.log`. The separate CI-style run discovered 107 tests and passed in 16.873 seconds with six original-data classes skipped because original CSVs are not committed (101 executed). This early CI-style run still executed a separate original-data web-upload test, so it did not establish data-free CI. The subsequent deployment-freeze checkpoint corrects that omission and adds a CI guard rejecting reads of the original CSV files; see [AZURE_HANDOFF.md](AZURE_HANDOFF.md) for final results. Dependency consistency (`pip check`), shell syntax, documentation links, ZIP integrity/exclusions and `git diff --check` also passed.

A new standalone integration test initially imported the application before configuring its in-memory database. Its fixtures cleared the working **local SQLite** retail and user tables. This was an audit mistake. The post-incident file was preserved locally for recovery. The original CSVs were used to restore 400 households, 67,284 products and 84,609 transactions; the known synthetic account introduced by that test was removed. No prior real account state could be verified or recovered from available local snapshots; the restored working database has no accounts. Previous local accounts must be restored from an independent backup or recreated. Do not infer that no accounts existed before the incident.

The test helper now forces an in-memory URL before application import, checks the actual SQLAlchemy engine, and fails if fixtures point elsewhere. A subprocess regression verifies that an inherited file-database setting cannot mutate a sentinel database. The restored working database SHA-256 remained identical across the subsequent full suite. Browser account creation and upload checks use a separate preview database. Original CSV hashes remain unchanged. Azure was never accessed.

The complete local Chrome walkthrough passed desktop/mobile checks on all eight authenticated pages, full original-file upload, 21 rendered charts, signup/login/logout and missing-token rejection. Additional browser checks passed all navigation links, invalid login, absent-household search, six combined dashboard filters/reset, basket product mode, household-risk table search/sort and category filter, and forecast target/region/department filters. Read-only authenticated HTTP smoke passed all six search/analytical endpoints. Evidence is recorded in ignored `.test-artifacts/phase7-browser.log`, `.test-artifacts/phase7-browser-filters.log` and `.test-artifacts/phase7-http-smoke.log`; screenshots use the `phase7-` prefix. These are local results, not proof of cloud deployment.

## Security and deployment preparation

Material fixes: stable production secret required; HTTPS Secure/HttpOnly/SameSite cookies; CSRF on state-changing forms; session rotation; hashed passwords; bounded registration/login inputs; administrator-only upload and reserved administrator signup names; sanitized database failures; SQL parameterization through SQLAlchemy; production startup does not automatically create schema; encrypted verified-certificate MSSQL connections required; bounded uploads; sensitive files excluded from archives. Secret-like configuration values were not copied into documentation or artifacts.

Dependency ranges are not an exact lockfile; retain the validated runtime artifact and record installed versions before release. The subsequent deployment-freeze work implements application login throttling using shared TLS Redis; see [AZURE_HANDOFF.md](AZURE_HANDOFF.md) for current results and remaining backend verification. Perimeter traffic controls remain recommended. Password recovery/email verification are not implemented; treat this as a controlled academic demonstration and arrange access safely. A deployment workflow existing in Git does not prove its secret, target application, runtime, driver, database or settings exist.

The exact proposed Azure Startup Command is **`bash startup.sh`**, executing:

```sh
gunicorn --bind 0.0.0.0:8000 --workers 1 --threads 2 --timeout 180 src.app:app
```

Use Python 3.12. Required settings: `APP_ENV=production`, stable `SECRET_KEY` of at least 32 characters, `DATABASE_URL` using `mssql+pyodbc` with ODBC Driver 18 and `Encrypt=yes&TrustServerCertificate=no`, exact comma-separated `RETAIL_ADMIN_USERS`, persistent `HOLIDAY_CACHE_DIR=/home/data/retail-holidays`, and `SCM_DO_BUILD_DURING_DEPLOYMENT=true`. Secrets must be provided securely. Configure HTTPS Only, TLS >=1.2 and perimeter traffic controls separately. Shared application login throttling requires `LOGIN_RATE_LIMIT_STORAGE_URI`; see the handoff. Verify unixODBC, Microsoft ODBC driver, CA trust and actual connectivity on the target; local SQLite/DDL compilation is not ODBC validation.

[DEPLOYMENT.md](DEPLOYMENT.md) supplies exact setup, schema, migration, backup, rollback, calendar warm-up and smoke steps. Summary: freeze writes; retain matched application/secret/settings versions; verify a restorable backup/PITR; migrate an authorized **copy** of the database, preserving `dbo.[user]`; explicitly review replacement of only the three incompatible legacy retail tables; initialize schema and import originals; check counts and permissions; cut over only after acceptance and authorization. Roll back to matched old code/database/settings, reconciling any post-cutover writes. No destructive SQL has been executed by this audit.

The workflow now builds/tests an allowlisted runtime archive. Deployment is manual-dispatch-only, explicitly requested, from main with a production environment gate. None of these remote actions has been run. Local holiday caches are excluded; independently warm the production persistent cache with `python -m src.holiday_calendar --years 2018,2019` before smoke testing. A cold unavailable provider shows a clear forecasting message and leaves unrelated pages usable.

## Remaining manual actions and deployment blockers

1. Recover or recreate required **local** user accounts following the incident; do not reuse the preview test accounts in production.
2. Supply teammate names, authorized original-data acquisition citation/URL/license and final deployed application URL. The dataset source must not be invented.
3. Review the deployment runbook and the proposed workflow. Explicit authorization remains necessary before any push, merge, Azure access, cloud migration or deployment.
4. Verify target App Service Python 3.12/startup, build setting, HTTPS, perimeter throttling, system ODBC/CA installation, managed secret settings, Azure SQL firewall/network and least-privilege permissions. No cloud state is verified.
5. Obtain/verify backup and execute the reviewed legacy migration on an authorized database copy; initialize approved administrator access and import original data via CLI. Check household 10 and all baselines before cutover.
6. Warm and inspect production holiday-cache provenance and failure behavior. Confirm persistence across restarts and provider access.
7. When authorized, deploy the reviewed artifact, execute read-only authenticated smoke checks and controlled upload tests on a disposable cloud dataset, check performance/timeouts and rollback, then capture cloud screenshots. Do not replace the grading dataset merely to test a partial upload.
8. Assemble the final report only after cloud verification; no DOCX is generated in this phase.

## Screenshot checklist

- Public HTTPS address and authenticated navigation; registration fields username/email/password, with passwords hidden.
- Household 10: 137 records, joined column headings and specified sort; household search success, absent and invalid cases.
- Administrator CSV form, successful counts and subsequent search; ordinary-user upload denial.
- Dashboard: six baseline KPIs, eight charts, six filters, changed filtered result, sampled-window labels and business insights.
- Basket analysis: positive-purchase policy, 8,201 baskets, support/confidence/lift, directional cross-selling rules, charts, filters and honest product-mode empty results.
- Churn: cohort coverage, risk counts, repeat rate, household explanations, sensitivity controls and retention recommendations; distinguish newly observed/never observed households.
- Forecasting: genuine external-source/provenance status, 2018/2019 split, three model metrics, charts, subgroup diagnostics and limitations.
- Final test summary, architecture, deployed version and healthy cloud startup. Hide connection strings, tokens, secrets and unnecessary personal information.

## Submission archive

Include README.md, requirements.txt, startup.sh, .env.example (blank secret placeholders), .gitignore, src/, tests/, scripts/, docs/ and the reviewed workflow. `scripts/package_source.py --submission` creates a source-review ZIP; it is not the final DOCX or proof of cloud execution.

Exclude original/filtered retail CSVs, database files, `.env` and credentials, private keys/certificates/publish profiles, `.venv`, `.git`, `.DS_Store`, holiday/browser caches, `.test-artifacts`, `.artifacts`, and IDE-local settings. Keep screenshots separately for the final report after reviewing privacy and provenance. Do not include unreconciled historic deployment claims as current evidence; docs/PHASE_HISTORY.md is explicitly historical.
