-- Verification for migration 046 (read-only).
SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME = 'ai_device'
  AND COLUMN_NAME IN (
    'requested_name', 'device_category', 'category_locked'
  )
ORDER BY COLUMN_NAME;

SELECT COLUMN_NAME
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME = 'ai_device'
  AND COLUMN_NAME IN (
    'id', 'mac_address', 'agent_id', 'alias', 'app_version',
    'requested_name', 'device_category', 'category_locked'
  )
ORDER BY COLUMN_NAME;
