-- =====================================================================
-- 04_gold_analytics.sql. Gold tables for trends and dashboards (BRD ANA-01 to ANA-04).
-- Rebuilt from the filing tables. Contact details are excluded (PII, NFR-06).
-- Run after 01 and 03. Safe to re-run: each statement replaces its table.
-- =====================================================================

-- One row per return, at its current version, with the values pivoted out.
CREATE OR REPLACE TABLE bcfsa_dev.analytics.filing_fact
CLUSTER BY (report_type_code, period_end)
COMMENT 'Current version of each return, values pivoted, with flag counts. No personal information.'
AS
WITH current_version AS (
  SELECT
    f.filing_id,
    f.display_ref,
    f.licensee_id,
    rt.code        AS report_type_code,
    rp.period_end,
    rp.due_date,
    f.status,
    f.lane,
    v.version_no,
    v.submitted_at
  FROM bcfsa_dev.filing.return_filing AS f
  JOIN bcfsa_dev.filing.reporting_period AS rp ON rp.period_id = f.period_id
  JOIN bcfsa_dev.filing.report_type AS rt      ON rt.report_type_id = rp.report_type_id
  JOIN bcfsa_dev.filing.return_version AS v
    ON v.filing_id = f.filing_id AND v.version_no = f.current_version_no
),
pivoted AS (
  SELECT
    filing_id,
    version_no,
    MAX(CASE WHEN field_key = 'revenue'        THEN value_number END) AS revenue,
    MAX(CASE WHEN field_key = 'expenses'       THEN value_number END) AS expenses,
    MAX(CASE WHEN field_key = 'netReported'    THEN value_number END) AS net_reported,
    MAX(CASE WHEN field_key = 'clients'        THEN value_number END) AS clients,
    MAX(CASE WHEN field_key = 'complaintsRec'  THEN value_number END) AS complaints_received,
    MAX(CASE WHEN field_key = 'complaintsRes'  THEN value_number END) AS complaints_resolved
  FROM bcfsa_dev.filing.return_value
  GROUP BY filing_id, version_no
),
flag_counts AS (
  SELECT filing_id, version_no, COUNT(*) AS flag_count
  FROM bcfsa_dev.review.flag
  GROUP BY filing_id, version_no
)
SELECT
  cv.filing_id,
  cv.display_ref,
  cv.licensee_id,
  lic.legal_name,
  lic.is_simulated,
  cv.report_type_code,
  cv.period_end,
  cv.due_date,
  cv.submitted_at,
  CAST(cv.submitted_at AS DATE) > cv.due_date            AS is_late,
  cv.status,
  cv.lane,
  cv.version_no,
  p.revenue,
  p.expenses,
  p.net_reported,
  p.clients,
  p.complaints_received,
  p.complaints_resolved,
  CASE WHEN p.clients > 0 THEN p.complaints_received / p.clients END  AS complaint_rate,
  CASE WHEN p.revenue > 0 THEN p.expenses / p.revenue END             AS expense_ratio,
  COALESCE(fc.flag_count, 0)                                           AS flag_count
FROM current_version AS cv
JOIN pivoted AS p
  ON p.filing_id = cv.filing_id AND p.version_no = cv.version_no
JOIN bcfsa_dev.filing.licensee AS lic
  ON lic.licensee_id = cv.licensee_id
LEFT JOIN flag_counts AS fc
  ON fc.filing_id = cv.filing_id AND fc.version_no = cv.version_no;

-- Trend by report type and period (ANA-01, ANA-02).
CREATE OR REPLACE TABLE bcfsa_dev.analytics.trend_by_period
CLUSTER BY (report_type_code, period_end)
COMMENT 'Timeliness, approval, flag and fast-track rates by report type and period.'
AS
SELECT
  report_type_code,
  period_end,
  COUNT(*)                                                    AS returns,
  SUM(CASE WHEN status = 'approved' THEN 1 ELSE 0 END)        AS approved,
  SUM(CASE WHEN is_late THEN 1 ELSE 0 END)                    AS late,
  SUM(CASE WHEN flag_count > 0 THEN 1 ELSE 0 END)             AS flagged,
  SUM(CASE WHEN lane = 'fast' THEN 1 ELSE 0 END)              AS fast_lane,
  ROUND(AVG(flag_count), 2)                                   AS avg_flags,
  ROUND(AVG(complaint_rate), 4)                               AS avg_complaint_rate,
  ROUND(AVG(expense_ratio), 4)                                AS avg_expense_ratio
FROM bcfsa_dev.analytics.filing_fact
GROUP BY report_type_code, period_end;

-- Flag outcomes by rule, to measure detection accuracy (RT-10).
CREATE OR REPLACE TABLE bcfsa_dev.analytics.flag_outcomes_by_rule
COMMENT 'How often each flag rule was confirmed or dismissed by reviewers.'
AS
SELECT
  rule_code,
  COUNT(*)                                                    AS raised,
  SUM(CASE WHEN outcome = 'confirmed' THEN 1 ELSE 0 END)      AS confirmed,
  SUM(CASE WHEN outcome = 'dismissed' THEN 1 ELSE 0 END)      AS dismissed,
  SUM(CASE WHEN outcome = 'open' THEN 1 ELSE 0 END)           AS still_open,
  ROUND(
    SUM(CASE WHEN outcome = 'confirmed' THEN 1 ELSE 0 END) /
    NULLIF(SUM(CASE WHEN outcome IN ('confirmed', 'dismissed') THEN 1 ELSE 0 END), 0), 3)
    AS confirmed_share
FROM bcfsa_dev.review.flag
GROUP BY rule_code;

-- Cross-licensee comparison, aggregated only (ANA-03). Excludes the licensee's identity.
CREATE OR REPLACE VIEW bcfsa_dev.analytics.v_peer_benchmark AS
SELECT
  report_type_code,
  period_end,
  COUNT(DISTINCT licensee_id)                               AS licensees,
  ROUND(PERCENTILE_APPROX(complaint_rate, 0.5), 4)          AS median_complaint_rate,
  ROUND(PERCENTILE_APPROX(expense_ratio, 0.5), 4)           AS median_expense_ratio,
  ROUND(PERCENTILE_APPROX(revenue, 0.5), 0)                 AS median_revenue
FROM bcfsa_dev.analytics.filing_fact
GROUP BY report_type_code, period_end;

-- Returned-filing reasons, to recommend clearer help text (ANA-05).
CREATE OR REPLACE VIEW bcfsa_dev.analytics.v_clarification_hotspots AS
SELECT
  cf.field_key,
  COUNT(*)                                                  AS requests
FROM bcfsa_dev.review.clarification_field AS cf
JOIN bcfsa_dev.review.clarification_request AS cr ON cr.request_id = cf.request_id
GROUP BY cf.field_key;

-- Fast-track outcomes (for the quality sample review).
CREATE OR REPLACE VIEW bcfsa_dev.analytics.v_fast_track_sample AS
SELECT
  fta.filing_id,
  fta.version_no,
  fta.is_eligible,
  fta.is_sampled,
  d.decision,
  d.lane
FROM bcfsa_dev.review.fast_track_assessment AS fta
LEFT JOIN bcfsa_dev.review.decision AS d
  ON d.filing_id = fta.filing_id AND d.version_no = fta.version_no
WHERE fta.is_eligible;
