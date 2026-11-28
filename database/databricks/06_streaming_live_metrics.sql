-- =====================================================================
-- 06_streaming_live_metrics.sql. Real-time layer (RT-01, RT-03, RT-04).
-- Databricks Declarative Pipelines (SQL). NOT validated locally.
-- Run as a pipeline with bcfsa_dev.bronze.filing_event as its source.
-- Adjust the watermark syntax to your Databricks runtime version.
-- =====================================================================

-- Silver: parse the raw JSON that the portal writes to bronze.
CREATE OR REFRESH STREAMING TABLE bcfsa_dev.analytics.filing_event_parsed
COMMENT 'Parsed filing events. One row per event.'
AS
SELECT
  event_id,
  event_type,
  event_ts,
  ingested_at,
  get_json_object(payload, '$.filing')                            AS display_ref,
  CAST(get_json_object(payload, '$.version') AS INT)              AS version_no,
  CAST(get_json_object(payload, '$.licensee_id') AS BIGINT)       AS licensee_id,
  CAST(get_json_object(payload, '$.period_end') AS DATE)          AS period_end
FROM STREAM bcfsa_dev.bronze.filing_event
WHERE event_type = 'filing.submitted';

-- Gold: filings per minute for the live trend chart (RT-04).
-- The watermark bounds how late an event may arrive before its minute is closed.
CREATE OR REFRESH STREAMING TABLE bcfsa_dev.analytics.live_filings_per_minute
COMMENT 'Filings per minute, for the reviewer live trend chart. Target: visible within 60 seconds of submission (RT-01).'
AS
SELECT
  window.start AS minute_start,
  COUNT(*)     AS filings
FROM STREAM bcfsa_dev.analytics.filing_event_parsed
  WATERMARK event_ts DELAY OF INTERVAL 2 MINUTES
GROUP BY window(event_ts, '1 minute');

-- Flags raised on arrival are written by the portal's rule service to review.check_result
-- and review.flag, not computed here. Streaming joins on flag rules would duplicate that
-- logic, which the portal keeps in one place (RT-02, RT-03).
