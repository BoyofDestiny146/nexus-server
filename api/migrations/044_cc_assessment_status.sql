-- Migration 044: explicit Care & Wellness assessment status.
--
-- Additive. Does not rewrite historical assessment rows, release held jobs,
-- notify caregivers, or change scheduled delivery.
-- Existing rows keep their stored risk level. The new status column defaults
-- to completed so historical records stay as stored. Readers treat a stored
-- parse_error concern as failed without updating that row.
--
-- Rollback:
--   ALTER TABLE ai_medical_assessment DROP COLUMN status;
--   ALTER TABLE ai_medical_assessment MODIFY risk_level VARCHAR(16) NOT NULL;
--
-- Created: 2026-12-29
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

ALTER TABLE ai_medical_assessment
  ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'completed';

ALTER TABLE ai_medical_assessment
  MODIFY risk_level VARCHAR(16) NULL;
