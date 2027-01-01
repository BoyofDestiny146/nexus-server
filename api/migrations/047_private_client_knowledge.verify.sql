-- Verification for migration 047 (read-only).
SELECT TABLE_NAME
FROM information_schema.TABLES
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME IN (
    'cc_private_client_library',
    'cc_private_knowledge_record',
    'cc_agent_private_knowledge'
  )
ORDER BY TABLE_NAME;

SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME IN (
    'cc_private_client_library',
    'cc_private_knowledge_record',
    'cc_agent_private_knowledge'
  )
ORDER BY TABLE_NAME, ORDINAL_POSITION;
