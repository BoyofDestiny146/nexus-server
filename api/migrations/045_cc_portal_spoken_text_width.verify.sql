-- Verify migration 045. Read-only.
SELECT COLUMN_NAME, COLUMN_TYPE
  FROM information_schema.COLUMNS
 WHERE TABLE_SCHEMA = DATABASE()
   AND TABLE_NAME = 'cc_portal_information_request'
   AND COLUMN_NAME = 'spoken_text';
