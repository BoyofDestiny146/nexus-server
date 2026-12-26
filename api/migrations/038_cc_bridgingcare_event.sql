-- Migration 038: local record of BridgingCare escalation and trigger-report JSON.
--
-- Additive. Does not enable scheduled assessment delivery.
-- Does not place calls or SMS.
--
-- Rollback:
--   DROP TABLE IF EXISTS cc_bridgingcare_event;
--
-- Created: 2026-12-26
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

CREATE TABLE IF NOT EXISTS cc_bridgingcare_event (
  id BIGINT NOT NULL AUTO_INCREMENT,
  event_key VARCHAR(160) NOT NULL,
  kind VARCHAR(32) NOT NULL,
  agent_id VARCHAR(32) NOT NULL,
  payload_json TEXT NOT NULL,
  status VARCHAR(32) NOT NULL,
  http_status INT NULL,
  response_json TEXT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cc_bridgingcare_event_key (event_key),
  KEY idx_cc_bridgingcare_event_agent (agent_id)
);
