-- Migration 047: Private Client Knowledge V1.0 (additive)
--
-- One logically isolated library per care client. Records stay in MariaDB.
-- They are never written into Master Knowledge Bases, Qdrant, or shared
-- knowledge sources. Defaults are disabled until an administrator enables
-- the client library and the assigned Agent.
--
-- Forward compatible: CREATE TABLE IF NOT EXISTS. Existing clients receive a
-- library row on first authorized access or compilation, still disabled.
--
-- Rollback of the feature does not require dropping tables. Revert the API /
-- XiaoZhi / UI code. Optional cleanup only:
--   DROP TABLE IF EXISTS cc_private_knowledge_record;
--   DROP TABLE IF EXISTS cc_agent_private_knowledge;
--   DROP TABLE IF EXISTS cc_private_client_library;
--
-- Created: 2027-01-01
-- DO NOT EXECUTE against live Nexus without a later deploy authorization.

CREATE TABLE IF NOT EXISTS cc_private_client_library (
  client_id              VARCHAR(32)  NOT NULL,
  organization_id        VARCHAR(32)  NULL,
  enabled                TINYINT(1)   NOT NULL DEFAULT 0,
  compilation_enabled    TINYINT(1)   NOT NULL DEFAULT 0,
  created_at             DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at             DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (client_id),
  KEY idx_cc_private_library_org (organization_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='careconnect: one private knowledge library per client; default disabled';

CREATE TABLE IF NOT EXISTS cc_private_knowledge_record (
  id                     BIGINT       NOT NULL AUTO_INCREMENT,
  knowledge_id           VARCHAR(36)  NOT NULL,
  client_id              VARCHAR(32)  NOT NULL,
  organization_id        VARCHAR(32)  NULL,
  category               VARCHAR(64)  NOT NULL,
  title                  VARCHAR(160) NOT NULL,
  content                VARCHAR(512) NOT NULL,
  source_type            VARCHAR(64)  NOT NULL,
  source_ref             VARCHAR(128) NOT NULL,
  observed_at            DATETIME     NULL,
  created_at             DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at             DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  review_status          VARCHAR(32)  NOT NULL DEFAULT 'unverified',
  visibility             VARCHAR(32)  NOT NULL DEFAULT 'staff_only',
  status                 VARCHAR(16)  NOT NULL DEFAULT 'active',
  content_hash           VARCHAR(64)  NOT NULL,
  provenance_json        TEXT         NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cc_private_knowledge_id (knowledge_id),
  UNIQUE KEY uq_cc_private_knowledge_source (client_id, source_type, source_ref),
  KEY idx_cc_private_knowledge_client (client_id, status, visibility, review_status),
  KEY idx_cc_private_knowledge_org (organization_id, client_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='careconnect: private client knowledge records with provenance';

CREATE TABLE IF NOT EXISTS cc_agent_private_knowledge (
  agent_key              VARCHAR(64)  NOT NULL,
  agent_kind             VARCHAR(16)  NOT NULL,
  client_id              VARCHAR(32)  NULL,
  enabled                TINYINT(1)   NOT NULL DEFAULT 0,
  authorized_by          BIGINT       NULL,
  authorized_at          DATETIME     NULL,
  updated_at             DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (agent_key),
  KEY idx_cc_agent_private_client (client_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='careconnect: per Solid device or Virtual Agent private knowledge authorization';
