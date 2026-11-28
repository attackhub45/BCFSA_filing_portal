-- =====================================================================
-- 05_security.sql. Unity Catalog access controls (NFR-01, NFR-05, NFR-06).
-- Unity Catalog only. NOT validated locally; test in a dev workspace first.
-- Group names are examples. Map them to your identity provider's groups.
--   portal_staff        reviewers and super admins (any licensee's filings)
--   portal_admins       account administrators (no filing content, NFR-06)
--   portal_pii_readers  staff allowed to see personal information
--   portal_licensees    licensee users (own entities only, via user_licensee_link)
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. Column mask: personal information in return_value (field_key = 'contact')
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION bcfsa_dev.admin.mask_return_text(value_text STRING, field_key STRING)
RETURN CASE
  WHEN field_key = 'contact' AND NOT is_account_group_member('portal_pii_readers')
    THEN regexp_replace(value_text, '^[^@]+', '***')          -- keeps the domain, hides the mailbox
  ELSE value_text
END;

ALTER TABLE bcfsa_dev.filing.return_value
  ALTER COLUMN value_text SET MASK bcfsa_dev.admin.mask_return_text USING COLUMNS (field_key);

-- ---------------------------------------------------------------------
-- 2. Row filter: licensee users see only their own entities' returns (FIL-01)
--    Staff see all. Admins see nothing from filing tables (NFR-06).
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION bcfsa_dev.admin.rf_return_scope(licensee_id BIGINT)
RETURN CASE
  WHEN is_account_group_member('portal_staff') THEN true
  WHEN is_account_group_member('portal_admins') THEN false
  ELSE licensee_id IN (
    SELECT l.licensee_id
    FROM bcfsa_dev.admin.user_licensee_link AS l
    JOIN bcfsa_dev.admin.app_user AS u ON u.user_id = l.user_id
    -- Map the Databricks identity to the portal user. Replace this join key with
    -- your identity mapping; username is the portal login and may differ from the account email.
    WHERE u.username = split(current_user(), '@')[0]
  )
END;

ALTER TABLE bcfsa_dev.filing.return_filing
  SET ROW FILTER bcfsa_dev.admin.rf_return_scope ON (licensee_id);

-- Child tables carry filing_id, not licensee_id, so they filter through the parent.
CREATE OR REPLACE FUNCTION bcfsa_dev.admin.rf_filing_scope(filing_id BIGINT)
RETURN CASE
  WHEN is_account_group_member('portal_staff') THEN true
  WHEN is_account_group_member('portal_admins') THEN false
  ELSE filing_id IN (
    SELECT f.filing_id
    FROM bcfsa_dev.filing.return_filing AS f
    JOIN bcfsa_dev.admin.user_licensee_link AS l ON l.licensee_id = f.licensee_id
    JOIN bcfsa_dev.admin.app_user AS u ON u.user_id = l.user_id
    WHERE u.username = split(current_user(), '@')[0]
  )
END;

ALTER TABLE bcfsa_dev.filing.return_version SET ROW FILTER bcfsa_dev.admin.rf_filing_scope ON (filing_id);
ALTER TABLE bcfsa_dev.filing.return_value   SET ROW FILTER bcfsa_dev.admin.rf_filing_scope ON (filing_id);
ALTER TABLE bcfsa_dev.filing.attachment     SET ROW FILTER bcfsa_dev.admin.rf_filing_scope ON (filing_id);

-- ---------------------------------------------------------------------
-- 3. Grants: schema-level, least privilege
-- ---------------------------------------------------------------------
GRANT USE CATALOG ON CATALOG bcfsa_dev TO `portal_staff`;
GRANT USE CATALOG ON CATALOG bcfsa_dev TO `portal_admins`;
GRANT USE CATALOG ON CATALOG bcfsa_dev TO `portal_licensees`;

GRANT SELECT ON SCHEMA bcfsa_dev.analytics TO `portal_staff`;
GRANT SELECT ON SCHEMA bcfsa_dev.filing    TO `portal_staff`;
GRANT SELECT ON SCHEMA bcfsa_dev.review    TO `portal_staff`;
GRANT SELECT ON SCHEMA bcfsa_dev.admin     TO `portal_admins`;
-- Licensees read the filing schema, but the row filters above limit what they see.
GRANT SELECT ON SCHEMA bcfsa_dev.filing    TO `portal_licensees`;

-- Audit is append-only at the table level. Only the portal service writes to it.
GRANT SELECT ON SCHEMA bcfsa_dev.audit TO `portal_staff`;
-- No MODIFY grant on audit.event is issued to any group.
