-- READ ONLY, AFTER typed retail migration. No login-backend change is required.
SELECT (SELECT COUNT_BIG(*) FROM dbo.households) AS households,
 (SELECT COUNT_BIG(*) FROM dbo.products) AS products,(SELECT COUNT_BIG(*) FROM dbo.transactions) AS transactions,
 (SELECT COUNT_BIG(*) FROM dbo.[user]) AS users;
SELECT COUNT(DISTINCT HSHD_NUM) AS active_households,COUNT(DISTINCT PRODUCT_NUM) AS products,
 COUNT(DISTINCT BASKET_NUM) AS baskets,SUM(SPEND) AS spending,SUM(UNITS) AS units,COUNT(DISTINCT PURCHASE_) AS dates,
 SUM(CASE WHEN TRY_CONVERT(bigint,HSHD_NUM)=10 THEN 1 ELSE 0 END) AS household10,
 SUM(CASE WHEN NOT ((MONTH(PURCHASE_) IN (8,10,12) AND DAY(PURCHASE_)>=25) OR
  (MONTH(PURCHASE_) IN (9,11) AND DAY(PURCHASE_)>=24)) THEN 1 ELSE 0 END) AS excluded_dates,
 SUM(CASE WHEN YEAR<>YEAR(PURCHASE_) THEN 1 ELSE 0 END) AS year_mismatches FROM dbo.transactions;
SELECT t.HSHD_NUM,t.BASKET_NUM,t.PURCHASE_ AS DATE,t.PRODUCT_NUM,p.DEPARTMENT,p.COMMODITY
 FROM dbo.transactions t JOIN dbo.households h ON h.HSHD_NUM=t.HSHD_NUM JOIN dbo.products p ON p.PRODUCT_NUM=t.PRODUCT_NUM
 WHERE TRY_CONVERT(bigint,t.HSHD_NUM)=10
 ORDER BY TRY_CONVERT(bigint,t.HSHD_NUM),TRY_CONVERT(bigint,t.BASKET_NUM),t.PURCHASE_,TRY_CONVERT(bigint,t.PRODUCT_NUM),p.DEPARTMENT,p.COMMODITY;
SELECT name,is_disabled,is_not_trusted FROM sys.check_constraints WHERE parent_object_id=OBJECT_ID('dbo.transactions');
SELECT name,is_disabled,is_not_trusted FROM sys.foreign_keys WHERE parent_object_id=OBJECT_ID('dbo.transactions');
-- Login procedure/table presence is intentionally not required: keep the
-- working deployed authentication backend unchanged.
-- Expected: 400 / 67284 / 84609 / 3 users; 347 / 24927 / 8238;
-- spending 318336.86; units 108513; dates 68; household10 137; violations 0.
-- Then execute actual app smoke/browser checks; SQL totals alone do not test ODBC,
-- all analytics, two-account authentication, concurrent budgets or CSV rollback.

-- Inspect the exact physical contract; DATE must not remain VARCHAR/MAX or DATETIME.
SELECT OBJECT_NAME(c.object_id) AS table_name,c.name,t.name AS data_type,c.max_length,c.precision,c.scale,c.is_nullable
 FROM sys.columns c JOIN sys.types t ON c.user_type_id=t.user_type_id
 WHERE c.object_id IN (OBJECT_ID('dbo.households'),OBJECT_ID('dbo.products'),OBJECT_ID('dbo.transactions'));
SELECT t.name AS table_name,i.name AS key_name,i.is_primary_key,c.name AS column_name,ic.key_ordinal
 FROM sys.tables t JOIN sys.indexes i ON i.object_id=t.object_id AND i.is_primary_key=1
 JOIN sys.index_columns ic ON ic.object_id=i.object_id AND ic.index_id=i.index_id
 JOIN sys.columns c ON c.object_id=ic.object_id AND c.column_id=ic.column_id
 WHERE t.object_id IN (OBJECT_ID('dbo.households'),OBJECT_ID('dbo.products'),OBJECT_ID('dbo.transactions'));
SELECT COLUMNPROPERTY(OBJECT_ID('dbo.[user]'),'id','IsIdentity') AS user_id_is_identity,
 (SELECT COUNT(*) FROM dbo.[user]) AS user_accounts;
-- Repeat effective runtime-permission checks from azure_preflight.sql afterward.
-- retail_acceptance.py verifies deterministic digests AND exact field/row counters.
