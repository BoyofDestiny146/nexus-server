-- Migration 036: Master Trigger Libraries, assignment, copy, overrides
--
-- Additive. Preserves 035 tables and any rows already stored there.
-- Master libraries do not execute independently and do not store device
-- credentials or mandatory physical device IDs.
--
-- Rollback:
--   DROP TABLE cc_trigger_assignment_history;
--   DROP TABLE cc_trigger_override;
--   DROP TABLE cc_trigger_assignment;
--   DROP TABLE cc_agent_trigger;
--   DROP TABLE cc_trigger_library_revision;
--   DROP TABLE cc_trigger_library_item;
--   DROP TABLE cc_trigger_library;
--
-- Created: 2026-12-26
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

CREATE TABLE IF NOT EXISTS cc_trigger_library (
  id BIGINT NOT NULL AUTO_INCREMENT,
  name VARCHAR(128) NOT NULL,
  description VARCHAR(512) NULL,
  enabled TINYINT NOT NULL DEFAULT 1,
  revision INT NOT NULL DEFAULT 1,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_cc_trigger_library_enabled (enabled)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cc_trigger_library_item (
  id BIGINT NOT NULL AUTO_INCREMENT,
  library_id BIGINT NOT NULL,
  name VARCHAR(128) NOT NULL,
  description VARCHAR(512) NULL,
  phrases_json TEXT NOT NULL,
  matching_method VARCHAR(16) NOT NULL,
  integration VARCHAR(32) NOT NULL,
  command_name VARCHAR(64) NOT NULL,
  arguments_json TEXT NOT NULL,
  spoken_response VARCHAR(240) NULL,
  priority INT NOT NULL DEFAULT 0,
  cooldown_seconds INT NOT NULL DEFAULT 0,
  enabled TINYINT NOT NULL DEFAULT 1,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_cc_trigger_library_item_library (library_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cc_trigger_library_revision (
  id BIGINT NOT NULL AUTO_INCREMENT,
  library_id BIGINT NOT NULL,
  revision INT NOT NULL,
  snapshot_json TEXT NOT NULL,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_cc_trigger_library_revision (library_id, revision)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cc_agent_trigger (
  id BIGINT NOT NULL AUTO_INCREMENT,
  agent_id VARCHAR(32) NOT NULL,
  source VARCHAR(16) NOT NULL,
  source_library_id BIGINT NULL,
  source_item_id BIGINT NULL,
  name VARCHAR(128) NOT NULL,
  description VARCHAR(512) NULL,
  phrases_json TEXT NOT NULL,
  matching_method VARCHAR(16) NOT NULL,
  integration VARCHAR(32) NOT NULL,
  command_name VARCHAR(64) NOT NULL,
  arguments_json TEXT NOT NULL,
  spoken_response VARCHAR(240) NULL,
  priority INT NOT NULL DEFAULT 0,
  cooldown_seconds INT NOT NULL DEFAULT 0,
  enabled TINYINT NOT NULL DEFAULT 1,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_cc_agent_trigger_agent (agent_id),
  KEY idx_cc_agent_trigger_library (source_library_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cc_trigger_assignment (
  id BIGINT NOT NULL AUTO_INCREMENT,
  library_id BIGINT NOT NULL,
  agent_id VARCHAR(32) NOT NULL,
  enabled TINYINT NOT NULL DEFAULT 1,
  assigned_revision INT NOT NULL DEFAULT 1,
  pending_review TINYINT NOT NULL DEFAULT 0,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cc_trigger_assignment (library_id, agent_id),
  KEY idx_cc_trigger_assignment_agent (agent_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cc_trigger_override (
  id BIGINT NOT NULL AUTO_INCREMENT,
  assignment_id BIGINT NOT NULL,
  library_item_id BIGINT NOT NULL,
  enabled TINYINT NULL,
  command_name VARCHAR(64) NULL,
  arguments_json TEXT NULL,
  phrases_json TEXT NULL,
  spoken_response VARCHAR(240) NULL,
  priority INT NULL,
  pending_review TINYINT NOT NULL DEFAULT 0,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cc_trigger_override (assignment_id, library_item_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cc_trigger_assignment_history (
  id BIGINT NOT NULL AUTO_INCREMENT,
  library_id BIGINT NULL,
  agent_id VARCHAR(32) NULL,
  action VARCHAR(32) NOT NULL,
  detail_json TEXT NULL,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_cc_trigger_assignment_history_library (library_id),
  KEY idx_cc_trigger_assignment_history_agent (agent_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Preserve any 035 agent-owned rows as agent-specific triggers.
INSERT INTO cc_agent_trigger (
  agent_id, source, name, description, phrases_json, matching_method,
  integration, command_name, arguments_json, spoken_response, priority,
  cooldown_seconds, enabled
)
SELECT
  agent_id, 'agent', name, description, phrases_json, matching_method,
  integration, command_name, arguments_json, spoken_response, priority,
  cooldown_seconds, enabled
FROM cc_command_trigger
WHERE NOT EXISTS (
  SELECT 1 FROM cc_agent_trigger existing
  WHERE existing.agent_id = cc_command_trigger.agent_id
    AND existing.name = cc_command_trigger.name
    AND existing.source = 'agent'
);
