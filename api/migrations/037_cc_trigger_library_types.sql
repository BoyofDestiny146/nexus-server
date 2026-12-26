-- Migration 037: trigger library types, ordered actions, events, simulated notifications
--
-- Additive. Existing libraries become Device Interaction. Existing Revel
-- columns stay in place so current triggers keep executing.
-- Does not enable BridgingCare delivery and does not release pending jobs.
--
-- Rollback:
--   DROP TABLE IF EXISTS cc_care_notification;
--   DROP TABLE IF EXISTS cc_trigger_event_action;
--   DROP TABLE IF EXISTS cc_trigger_event;
--   ALTER TABLE cc_agent_trigger DROP COLUMN actions_json;
--   ALTER TABLE cc_trigger_library_item DROP COLUMN actions_json;
--   ALTER TABLE cc_trigger_library DROP COLUMN library_type;
--
-- Created: 2026-12-26
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

ALTER TABLE cc_trigger_library
  ADD COLUMN IF NOT EXISTS library_type VARCHAR(32) NOT NULL DEFAULT 'device_interaction';

ALTER TABLE cc_trigger_library_item
  ADD COLUMN IF NOT EXISTS actions_json TEXT NULL;

ALTER TABLE cc_agent_trigger
  ADD COLUMN IF NOT EXISTS actions_json TEXT NULL;

UPDATE cc_trigger_library
   SET library_type = 'device_interaction'
 WHERE library_type IS NULL OR library_type = '';

CREATE TABLE IF NOT EXISTS cc_trigger_event (
  id BIGINT NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(160) NOT NULL,
  agent_id VARCHAR(32) NOT NULL,
  message_id BIGINT NULL,
  trigger_id VARCHAR(64) NULL,
  trigger_name VARCHAR(128) NULL,
  matched_phrase VARCHAR(200) NULL,
  source VARCHAR(32) NOT NULL,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cc_trigger_event_key (idempotency_key),
  KEY idx_cc_trigger_event_agent (agent_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cc_trigger_event_action (
  id BIGINT NOT NULL AUTO_INCREMENT,
  event_id BIGINT NOT NULL,
  action_type VARCHAR(32) NOT NULL,
  sort_order INT NOT NULL DEFAULT 0,
  status VARCHAR(32) NOT NULL,
  result_json TEXT NULL,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cc_trigger_event_action (event_id, action_type, sort_order),
  KEY idx_cc_trigger_event_action_event (event_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cc_care_notification (
  id BIGINT NOT NULL AUTO_INCREMENT,
  event_id BIGINT NULL,
  agent_id VARCHAR(32) NOT NULL,
  organization_id VARCHAR(32) NULL,
  severity VARCHAR(16) NOT NULL,
  message VARCHAR(240) NOT NULL,
  status VARCHAR(32) NOT NULL,
  delivery_confirmed TINYINT NOT NULL DEFAULT 0,
  created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_cc_care_notification_agent (agent_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
