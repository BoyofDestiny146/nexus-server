-- Migration 043: persistent administrator setting for global Portal execution.
--
-- Additive. Does not enable live Portal POST, authorize any Agent, rewrite
-- resident maps, or change scheduled assessment delivery.
--
-- Runtime live execution is ON only when BOTH are true:
--   1. Deployment interlock BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED
--   2. Administrator setting in cc_portal_execution_setting
-- Missing or invalid administrator configuration fails closed (OFF).
--
-- Rollback:
--   DROP TABLE IF EXISTS cc_portal_execution_audit;
--   DROP TABLE IF EXISTS cc_portal_execution_setting;
--
-- Created: 2026-12-29
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

CREATE TABLE IF NOT EXISTS cc_portal_execution_setting (
  id BIGINT NOT NULL AUTO_INCREMENT,
  setting_key VARCHAR(64) NOT NULL,
  enabled SMALLINT NOT NULL DEFAULT 0,
  updated_by BIGINT NULL,
  updated_by_username VARCHAR(50) NULL,
  updated_at DATETIME NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cc_portal_execution_setting_key (setting_key)
);

CREATE TABLE IF NOT EXISTS cc_portal_execution_audit (
  id BIGINT NOT NULL AUTO_INCREMENT,
  enabled SMALLINT NOT NULL,
  changed_by BIGINT NULL,
  changed_by_username VARCHAR(50) NULL,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_cc_portal_execution_audit_created (created_at)
);
