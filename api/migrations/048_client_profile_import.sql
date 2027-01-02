-- Migration 048: Client Profile Import and First Encounter V1.0 (additive)
--
-- Tracks the server-side import of an authorized BridgingCare Getting to
-- Know You profile into the existing Private Client Knowledge library.
-- Association identifiers come only from cc_bridgingcare_companion_map.
-- Live BridgingCare transfer stays disabled. This migration does not enable
-- the personal-profile endpoint, polling, or device authentication changes.
--
-- Rollback of the feature does not require dropping the table. Revert the
-- API / XiaoZhi / UI code. Optional cleanup only:
--   DROP TABLE IF EXISTS cc_client_profile_import;
--
-- Created: 2027-01-01
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

CREATE TABLE IF NOT EXISTS cc_client_profile_import (
  client_id                      VARCHAR(32)  NOT NULL,
  organization_id                VARCHAR(32)  NULL,
  companion_id                   VARCHAR(64)  NULL,
  account_id                     VARCHAR(64)  NULL,
  bridgingcare_client_id         VARCHAR(64)  NULL,
  import_status                  VARCHAR(32)  NOT NULL DEFAULT 'not_imported',
  imported_revision              INT          NULL,
  last_successful_sync_at        DATETIME     NULL,
  last_authorization_verified_at DATETIME     NULL,
  authorization_usable           TINYINT(1)   NOT NULL DEFAULT 0,
  last_status                    VARCHAR(32)  NULL,
  last_error_category            VARCHAR(64)  NULL,
  import_lock_until              DATETIME     NULL,
  import_lock_owner              VARCHAR(64)  NULL,
  first_encounter_status         VARCHAR(32)  NOT NULL DEFAULT 'pending',
  first_encounter_updated_at     DATETIME     NULL,
  introduction_queued_at         DATETIME     NULL,
  introduction_delivered_at      DATETIME     NULL,
  created_at                     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at                     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (client_id),
  KEY idx_cc_profile_import_org (organization_id, client_id),
  KEY idx_cc_profile_import_companion (companion_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='careconnect: BridgingCare profile import and First Encounter state';
