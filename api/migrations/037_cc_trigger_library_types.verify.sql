-- Verify migration 037. Read-only checks.
SELECT COLUMN_NAME
  FROM information_schema.COLUMNS
 WHERE TABLE_SCHEMA = DATABASE()
   AND TABLE_NAME = 'cc_trigger_library'
   AND COLUMN_NAME = 'library_type';

SELECT TABLE_NAME
  FROM information_schema.TABLES
 WHERE TABLE_SCHEMA = DATABASE()
   AND TABLE_NAME IN ('cc_trigger_event', 'cc_trigger_event_action', 'cc_care_notification');
