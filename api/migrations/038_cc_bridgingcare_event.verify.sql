-- Verify migration 038. Read-only checks.
SELECT TABLE_NAME
  FROM information_schema.TABLES
 WHERE TABLE_SCHEMA = DATABASE()
   AND TABLE_NAME = 'cc_bridgingcare_event';
