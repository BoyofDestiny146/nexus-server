-- Migration 035: Command Trigger Library
--
-- Additive. Creates trigger, approved-command, and history tables.
-- Does not alter existing Revel, client, device, or chat tables.
-- Does not rewrite historical rows.
--
-- Rollback:
--   DROP TABLE cc_command_trigger_history;
--   DROP TABLE cc_command_approved;
--   DROP TABLE cc_command_trigger;
--
-- Created: 2026-12-26
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

CREATE TABLE IF NOT EXISTS cc_command_trigger (
  id BIGINT NOT NULL AUTO_INCREMENT,
  name VARCHAR(128) NOT NULL,
  description VARCHAR(512) NULL,
  phrases_json TEXT NOT NULL,
  matching_method VARCHAR(16) NOT NULL,
  integration VARCHAR(32) NOT NULL,
  command_name VARCHAR(64) NOT NULL,
  arguments_json TEXT NOT NULL,
  agent_id VARCHAR(32) NOT NULL,
  device_mac VARCHAR(32) NULL,
  target_display VARCHAR(64) NULL,
  spoken_response VARCHAR(240) NULL,
  priority INT NOT NULL DEFAULT 0,
  cooldown_seconds INT NOT NULL DEFAULT 0,
  enabled TINYINT NOT NULL DEFAULT 1,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_cc_command_trigger_agent (agent_id),
  KEY idx_cc_command_trigger_integration (integration),
  KEY idx_cc_command_trigger_enabled (enabled)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cc_command_approved (
  id BIGINT NOT NULL AUTO_INCREMENT,
  integration VARCHAR(32) NOT NULL,
  command_name VARCHAR(64) NOT NULL,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cc_command_approved (integration, command_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cc_command_trigger_history (
  id BIGINT NOT NULL AUTO_INCREMENT,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  trigger_id BIGINT NULL,
  trigger_name VARCHAR(128) NULL,
  source VARCHAR(32) NOT NULL,
  target VARCHAR(64) NULL,
  command_name VARCHAR(64) NULL,
  matching_method VARCHAR(16) NULL,
  result_json TEXT NULL,
  duration_ms INT NULL,
  agent_id VARCHAR(32) NULL,
  device_mac VARCHAR(32) NULL,
  PRIMARY KEY (id),
  KEY idx_cc_command_trigger_history_created (created_at),
  KEY idx_cc_command_trigger_history_trigger (trigger_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
