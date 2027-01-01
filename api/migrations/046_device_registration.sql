-- Migration 046: optional Solid Agent registration metadata (additive)
--
-- Adds nullable companion-name suggestion, hardware category, and an
-- administrator category lock on ai_device. Existing rows stay unchanged:
-- NULL device_category displays as Unknown / Legacy Device and is not
-- rewritten from the historical W1-A / sensecap_watcher default.
--
-- Does not alter agent_id, alias, client_device_id, personality_id,
-- Portal authorization, BridgingCare, or resident associations.
--
-- Forward compatible / idempotent: ADD COLUMN IF NOT EXISTS (MariaDB 10.3+ / 10.11).
-- Re-applying this file is a no-op once the columns exist.
--
-- Rollback of the feature does NOT require dropping the columns. Revert the
-- API / XiaoZhi / UI code; leftover NULLs keep legacy display. Old code never
-- SELECTs these columns. Optional cleanup only:
--   ALTER TABLE ai_device
--     DROP COLUMN requested_name,
--     DROP COLUMN device_category,
--     DROP COLUMN category_locked;
--
-- Created: 2027-01-01
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

ALTER TABLE ai_device
  ADD COLUMN IF NOT EXISTS requested_name VARCHAR(64) NULL
    COMMENT 'careconnect: companion name suggested at commissioning (not unique, not auth)',
  ADD COLUMN IF NOT EXISTS device_category VARCHAR(32) NULL
    COMMENT 'careconnect: thirdreality|m5stack|sensecap|other|unknown; NULL = legacy',
  ADD COLUMN IF NOT EXISTS category_locked TINYINT NOT NULL DEFAULT 0
    COMMENT 'careconnect: 1 when an administrator approved or corrected device_category';
