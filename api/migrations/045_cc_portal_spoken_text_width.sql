-- Migration 045: widen Portal conversational spoken_text to 800 characters.
--
-- Additive. Does not change assessment, escalation, Digital Signage, or
-- trigger-report JSON. Does not enable live Portal POST.
--
-- Rollback:
--   ALTER TABLE cc_portal_information_request MODIFY spoken_text VARCHAR(500) NULL;
--
-- Created: 2026-12-30
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

ALTER TABLE cc_portal_information_request
  MODIFY spoken_text VARCHAR(800) NULL;
