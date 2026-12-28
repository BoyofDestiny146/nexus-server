-- Migration 042: per-Agent Portal authorization and temporary synthetic association.
--
-- Additive. Does not enable live Portal POST, rewrite resident maps, or
-- change scheduled assessment delivery.
--
-- Rollback:
--   DROP TABLE IF EXISTS cc_portal_test_association;
--   DROP TABLE IF EXISTS cc_agent_portal_authorization;
--
-- Created: 2026-12-28
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

CREATE TABLE IF NOT EXISTS cc_agent_portal_authorization (
  id BIGINT NOT NULL AUTO_INCREMENT,
  agent_id VARCHAR(32) NOT NULL,
  enabled SMALLINT NOT NULL DEFAULT 0,
  authorized_by BIGINT NULL,
  authorized_at DATETIME NULL,
  updated_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cc_agent_portal_auth_agent (agent_id)
);

CREATE TABLE IF NOT EXISTS cc_portal_test_association (
  id BIGINT NOT NULL AUTO_INCREMENT,
  agent_id VARCHAR(32) NOT NULL,
  companion_id VARCHAR(64) NOT NULL,
  account_id VARCHAR(64) NOT NULL,
  client_id VARCHAR(64) NOT NULL,
  designated_device_mac VARCHAR(50) NULL,
  authorized SMALLINT NOT NULL DEFAULT 0,
  staging_only SMALLINT NOT NULL DEFAULT 1,
  expires_at DATETIME NOT NULL,
  created_by BIGINT NULL,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cc_portal_test_agent (agent_id),
  UNIQUE KEY uq_cc_portal_test_companion (companion_id)
);
