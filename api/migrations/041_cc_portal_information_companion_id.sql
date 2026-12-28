-- Migration 041: Portal information companion id length.
--
-- Additive. companionId is the stored BridgingCare registeredDeviceId, max 64.
-- Does not enable live Portal POST or scheduled assessment delivery.
--
-- Rollback:
--   ALTER TABLE cc_portal_information_request
--     MODIFY COLUMN companion_id VARCHAR(32) NULL;
--
-- Created: 2026-12-28
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

ALTER TABLE cc_portal_information_request
  MODIFY COLUMN companion_id VARCHAR(64) NULL;
