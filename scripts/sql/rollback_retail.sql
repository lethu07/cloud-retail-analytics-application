-- REVIEWED OPERATOR TEMPLATE; do not execute until rollback is authorized.
-- Reverses migration, NOT an individual upload. No dbo.[user] DML/DDL.
DECLARE @Approved bit=0,@ConfirmedNoUnreconciledWrites bit=0,@ExpectedUsers int=3;
IF DB_NAME()<>'user-db' THROW 50039,'Unexpected rollback database; review target',1;
IF @Approved<>1 OR @ConfirmedNoUnreconciledWrites<>1 THROW 50040,'Rollback requires explicit review and write reconciliation',1;
SET XACT_ABORT ON;
BEGIN TRY
 BEGIN TRANSACTION;
 DECLARE @r int;
 EXEC @r=sys.sp_getapplock @Resource='retail_dataset_replace',@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=60000;
 IF @r<0 THROW 50041,'Rollback lock unavailable',1;
 -- Compare full account rows internally without displaying password hashes.
 DECLARE @users TABLE(id int,username varbinary(max),email varbinary(max),password_hash varbinary(max));
 INSERT @users SELECT id,CONVERT(varbinary(max),username),CONVERT(varbinary(max),email),CONVERT(varbinary(max),password_hash) FROM dbo.[user] WITH(TABLOCKX,HOLDLOCK);
 IF (SELECT COUNT(*) FROM @users)<>@ExpectedUsers THROW 50044,'Account count changed; stop for review',1;
 IF SCHEMA_ID('retail_failed_v7') IS NOT NULL THROW 50042,'Failed-version schema exists; refuse overwrite',1;
 IF OBJECT_ID('retail_legacy_v7.households','U') IS NULL OR OBJECT_ID('retail_legacy_v7.products','U') IS NULL OR OBJECT_ID('retail_legacy_v7.transactions','U') IS NULL
  THROW 50043,'Original tables unavailable; use approved independent recovery',1;
 IF (SELECT COUNT_BIG(*) FROM retail_legacy_v7.households)<>400 OR
    (SELECT COUNT_BIG(*) FROM retail_legacy_v7.products)<>67284 OR
    (SELECT COUNT_BIG(*) FROM retail_legacy_v7.transactions)<>84609
  THROW 50045,'Legacy snapshot counts changed; do not switch',1;
 EXEC('CREATE SCHEMA retail_failed_v7 AUTHORIZATION dbo');
 ALTER SCHEMA retail_failed_v7 TRANSFER dbo.transactions;
 ALTER SCHEMA retail_failed_v7 TRANSFER dbo.products;
 ALTER SCHEMA retail_failed_v7 TRANSFER dbo.households;
 ALTER SCHEMA dbo TRANSFER retail_legacy_v7.households;
 ALTER SCHEMA dbo TRANSFER retail_legacy_v7.products;
 ALTER SCHEMA dbo TRANSFER retail_legacy_v7.transactions;
 IF EXISTS(SELECT * FROM @users EXCEPT SELECT id,CONVERT(varbinary(max),username),CONVERT(varbinary(max),email),CONVERT(varbinary(max),password_hash) FROM dbo.[user]) OR
    EXISTS(SELECT id,CONVERT(varbinary(max),username),CONVERT(varbinary(max),email),CONVERT(varbinary(max),password_hash) FROM dbo.[user] EXCEPT SELECT * FROM @users)
  THROW 50046,'Authentication changed; rollback aborted',1;
 COMMIT;
END TRY
BEGIN CATCH
 IF XACT_STATE()<>0 ROLLBACK;
 THROW;
END CATCH;
-- Keep failed/legacy tables for reconciliation. No automatic DROP or cleanup.
-- Reapply reviewed grants; validate all three users and the retained working
-- read-compatible artifact/settings. Upload will again reject legacy schemas.
-- Do not assume rollback if the network fails during COMMIT: inspect state.
