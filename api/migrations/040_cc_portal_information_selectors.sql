-- Migration 040: optional Portal information selectors.
--
-- Additive. Does not change assessment, escalation, or trigger-report JSON.
-- Does not enable scheduled assessment delivery or live Portal POST.
--
-- Rollback:
--   ALTER TABLE cc_portal_information_request
--     DROP COLUMN metric,
--     DROP COLUMN sensor_type,
--     DROP COLUMN device_id;
--
-- Created: 2026-12-28
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

ALTER TABLE cc_portal_information_request
  ADD COLUMN metric VARCHAR(64) NULL,
  ADD COLUMN sensor_type VARCHAR(32) NULL,
  ADD COLUMN device_id VARCHAR(80) NULL;
