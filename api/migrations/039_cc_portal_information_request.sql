-- Migration 039: server-side Portal information request context.
--
-- Additive. Does not change assessment, escalation, or trigger-report JSON.
-- Does not enable scheduled assessment delivery.
-- Mock adapter only until BridgingCare Henry agrees the live contract.
--
-- Rollback:
--   DROP TABLE IF EXISTS cc_portal_information_request;
--
-- Created: 2026-12-28
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

CREATE TABLE IF NOT EXISTS cc_portal_information_request (
  id BIGINT NOT NULL AUTO_INCREMENT,
  request_id VARCHAR(64) NOT NULL,
  correlation_id VARCHAR(64) NOT NULL,
  organization_id VARCHAR(32) NULL,
  authorized_resident_id VARCHAR(32) NOT NULL,
  agent_id VARCHAR(32) NOT NULL,
  agent_type VARCHAR(16) NOT NULL,
  conversation_session_id VARCHAR(80) NULL,
  information_type VARCHAR(64) NOT NULL,
  account_id VARCHAR(64) NULL,
  client_id VARCHAR(64) NULL,
  companion_id VARCHAR(32) NULL,
  status VARCHAR(32) NOT NULL,
  spoken_text VARCHAR(500) NULL,
  speech_delivered TINYINT NOT NULL DEFAULT 0,
  response_json TEXT NULL,
  expires_at DATETIME NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cc_portal_info_request_id (request_id),
  UNIQUE KEY uq_cc_portal_info_correlation (correlation_id),
  KEY idx_cc_portal_info_agent (agent_id),
  KEY idx_cc_portal_info_session (conversation_session_id)
);
