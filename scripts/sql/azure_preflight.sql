-- READ ONLY. Run manually with metadata visibility; do not paste secret output.
SET LANGUAGE us_english;
SELECT DB_NAME() AS database_name;
SELECT s.name AS schema_name,t.name AS table_name,c.name AS column_name,ty.name AS type_name,
 c.max_length,c.precision,c.scale,c.is_nullable,c.is_identity
 FROM sys.tables t JOIN sys.schemas s ON t.schema_id=s.schema_id
 JOIN sys.columns c ON c.object_id=t.object_id JOIN sys.types ty ON c.user_type_id=ty.user_type_id
 WHERE s.name='dbo' AND t.name IN ('households','products','transactions','user') ORDER BY t.name,c.column_id;
SELECT OBJECT_SCHEMA_NAME(i.object_id) AS schema_name,OBJECT_NAME(i.object_id) AS table_name,
 i.name,i.type_desc,i.is_primary_key,i.is_unique,c.name AS column_name,ic.key_ordinal
 FROM sys.indexes i JOIN sys.index_columns ic ON i.object_id=ic.object_id AND i.index_id=ic.index_id
 JOIN sys.columns c ON c.object_id=ic.object_id AND c.column_id=ic.column_id
 WHERE i.object_id IN (OBJECT_ID('dbo.households'),OBJECT_ID('dbo.products'),OBJECT_ID('dbo.transactions'),OBJECT_ID('dbo.[user]'));
SELECT name,OBJECT_NAME(parent_object_id) AS table_name,is_disabled,is_not_trusted FROM sys.foreign_keys;
SELECT name,OBJECT_NAME(parent_object_id) AS table_name,is_disabled,is_not_trusted,definition FROM sys.check_constraints;
SELECT name,OBJECT_NAME(parent_id) AS table_name FROM sys.triggers WHERE parent_class=1;
SELECT OBJECT_SCHEMA_NAME(referencing_id) AS schema_name,OBJECT_NAME(referencing_id) AS dependent_object,
 OBJECT_NAME(referenced_id) AS referenced_object FROM sys.sql_expression_dependencies
 WHERE referenced_id IN (OBJECT_ID('dbo.households'),OBJECT_ID('dbo.products'),OBJECT_ID('dbo.transactions'));
SELECT name,base_object_name FROM sys.synonyms WHERE PARSENAME(base_object_name,1) IN ('households','products','transactions');
SELECT (SELECT COUNT_BIG(*) FROM dbo.households) AS households,
 (SELECT COUNT_BIG(*) FROM dbo.products) AS products,(SELECT COUNT_BIG(*) FROM dbo.transactions) AS transactions,
 (SELECT COUNT_BIG(*) FROM dbo.[user]) AS users;
SELECT 'household keys' AS issue,COUNT(*) AS duplicate_groups FROM
 (SELECT HSHD_NUM FROM dbo.households GROUP BY HSHD_NUM HAVING COUNT(*)>1) d
UNION ALL SELECT 'product keys',COUNT(*) FROM
 (SELECT PRODUCT_NUM FROM dbo.products GROUP BY PRODUCT_NUM HAVING COUNT(*)>1) d
UNION ALL SELECT 'basket/product keys',COUNT(*) FROM
 (SELECT BASKET_NUM,PRODUCT_NUM FROM dbo.transactions GROUP BY BASKET_NUM,PRODUCT_NUM HAVING COUNT(*)>1) d
UNION ALL SELECT 'user IDs',COUNT(*) FROM
 (SELECT id FROM dbo.[user] GROUP BY id HAVING COUNT(*)>1) d;
-- Expand two-digit years explicitly with the supplied YEAR, not server cutoff.
WITH parsed AS (
 SELECT *,CASE WHEN YEAR BETWEEN 2000 AND 2099 AND LEN(LTRIM(RTRIM(PURCHASE_)))=9
  AND RIGHT(LTRIM(RTRIM(PURCHASE_)),2)=RIGHT(CONVERT(varchar(20),YEAR),2)
  THEN TRY_CONVERT(date,LEFT(LTRIM(RTRIM(PURCHASE_)),7)+CONVERT(varchar(20),YEAR),106) END AS purchase_date
 FROM dbo.transactions
)
SELECT COUNT_BIG(*) AS transactions,COUNT(DISTINCT HSHD_NUM) AS active_households,
 COUNT(DISTINCT PRODUCT_NUM) AS products,COUNT(DISTINCT BASKET_NUM) AS baskets,
 SUM(TRY_CONVERT(decimal(14,2),SPEND)) AS net_spending,SUM(UNITS) AS net_units,COUNT(DISTINCT purchase_date) AS dates,
 SUM(CASE WHEN HSHD_NUM=10 THEN 1 ELSE 0 END) AS household10,
 SUM(CASE WHEN purchase_date IS NULL THEN 1 ELSE 0 END) AS invalid_dates,
 SUM(CASE WHEN purchase_date IS NOT NULL AND NOT
  ((MONTH(purchase_date) IN (8,10,12) AND DAY(purchase_date)>=25) OR
   (MONTH(purchase_date) IN (9,11) AND DAY(purchase_date)>=24)) THEN 1 ELSE 0 END) AS excluded_dates,
 SUM(CASE WHEN YEAR<>YEAR(purchase_date) THEN 1 ELSE 0 END) AS year_mismatches,
 SUM(CASE WHEN SPEND IS NULL OR TRY_CONVERT(decimal(14,2),SPEND) IS NULL OR ABS(SPEND-ROUND(SPEND,2))>0.0000001 THEN 1 ELSE 0 END) AS spending_issues,
 SUM(CASE WHEN HSHD_NUM IS NULL OR HSHD_NUM<0 OR PRODUCT_NUM IS NULL OR PRODUCT_NUM<0 OR BASKET_NUM IS NULL OR BASKET_NUM<0 OR UNITS IS NULL OR UNITS NOT BETWEEN -2147483648 AND 2147483647 OR WEEK_NUM IS NULL OR WEEK_NUM NOT BETWEEN 1 AND 53 OR STORE_R IS NULL OR LEN(STORE_R)>200 THEN 1 ELSE 0 END) AS required_field_issues
 FROM parsed;
SELECT COUNT_BIG(*) AS transaction_orphans FROM dbo.transactions t
 LEFT JOIN dbo.households h ON h.HSHD_NUM=t.HSHD_NUM LEFT JOIN dbo.products p ON p.PRODUCT_NUM=t.PRODUCT_NUM
 WHERE h.HSHD_NUM IS NULL OR p.PRODUCT_NUM IS NULL;
-- Review required categorical lengths/codes; Python migration validation checks
-- every dimension field, null marker, key and basket identity before any DDL.
SELECT COUNT(*) AS household_code_issues FROM dbo.households WHERE L IS NULL OR LTRIM(RTRIM(L)) NOT IN ('Y','N');
SELECT COUNT(*) AS product_code_issues FROM dbo.products WHERE NATURAL_ORGANIC_FLAG IS NULL OR NATURAL_ORGANIC_FLAG NOT IN ('Y','N')
 OR DEPARTMENT IS NULL OR COMMODITY IS NULL OR BRAND_TY IS NULL
 OR LEN(DEPARTMENT)>200 OR LEN(COMMODITY)>200 OR LEN(BRAND_TY)>200;

-- Remaining manual checks (December 6: preserve THREE current accounts).
SELECT COLUMNPROPERTY(OBJECT_ID('dbo.[user]'),'id','IsIdentity') AS user_id_is_identity,
 IDENT_CURRENT('dbo.[user]') AS current_identity_value;
SELECT name AS file_name,type_desc,size*8.0/1024 AS allocated_mb,
 CASE WHEN type=0 THEN FILEPROPERTY(name,'SpaceUsed')*8.0/1024 END AS used_mb
 FROM sys.database_files;
SELECT TRY_CONVERT(bigint,DATABASEPROPERTYEX(DB_NAME(),'MaxSizeInBytes')) AS max_database_bytes;
-- May require monitoring permissions; if denied, ask the owner for Portal values.
SELECT total_log_size_in_bytes,used_log_space_in_bytes,used_log_space_in_percent FROM sys.dm_db_log_space_usage;
-- Execute the following under the ACTUAL application DB principal, not merely
-- an administrator. No impersonation or permission changes are performed.
SELECT CURRENT_USER AS database_principal;
SELECT v.object_name,
 HAS_PERMS_BY_NAME(v.object_name,'OBJECT','SELECT') AS can_select,
 HAS_PERMS_BY_NAME(v.object_name,'OBJECT','INSERT') AS can_insert,
 HAS_PERMS_BY_NAME(v.object_name,'OBJECT','DELETE') AS can_delete,
 HAS_PERMS_BY_NAME(v.object_name,'OBJECT','VIEW DEFINITION') AS can_view_definition
 FROM (VALUES('dbo.households'),('dbo.products'),('dbo.transactions'),('dbo.[user]')) v(object_name);
SELECT HAS_PERMS_BY_NAME('sys.sp_getapplock','OBJECT','EXECUTE') AS can_execute_application_lock;
-- Record schema/database grants and roles; object-level grants alone are not the
-- effective permission set. Keep principal names private where appropriate.
SELECT r.name AS role_name,m.name AS member_name FROM sys.database_role_members rm
 JOIN sys.database_principals r ON r.principal_id=rm.role_principal_id
 JOIN sys.database_principals m ON m.principal_id=rm.member_principal_id;
SELECT class_desc,major_id,permission_name,state_desc,USER_NAME(grantee_principal_id) AS grantee
 FROM sys.database_permissions WHERE class IN (0,1,3);

-- Remaining data checks not established by matching aggregate totals.
SELECT COUNT(*) AS invalid_household_ids FROM dbo.households WHERE HSHD_NUM IS NULL OR HSHD_NUM<0;
SELECT COUNT(*) AS invalid_product_ids FROM dbo.products WHERE PRODUCT_NUM IS NULL OR PRODUCT_NUM<0;
SELECT COUNT(*) AS product_required_text_issues FROM dbo.products
 WHERE LTRIM(RTRIM(DEPARTMENT))='' OR LTRIM(RTRIM(COMMODITY))='' OR LTRIM(RTRIM(BRAND_TY))='';
WITH parsed AS (
 SELECT BASKET_NUM,HSHD_NUM,TRY_CONVERT(date,LEFT(LTRIM(RTRIM(PURCHASE_)),7)+CONVERT(varchar(20),YEAR),106) AS purchase_date,
 CONVERT(nvarchar(200),LTRIM(RTRIM(STORE_R))) COLLATE Latin1_General_100_BIN2 AS region
 FROM dbo.transactions
)
SELECT COUNT(*) AS inconsistent_basket_groups FROM (
 SELECT BASKET_NUM FROM parsed GROUP BY BASKET_NUM
 HAVING MIN(HSHD_NUM)<>MAX(HSHD_NUM) OR COUNT(DISTINCT purchase_date)>1 OR COUNT(DISTINCT region)>1
) b;
-- Full Python dry-run also checks every demographic length/null marker, all
-- required categorical values, int32 bounds and duplicate line identities.
