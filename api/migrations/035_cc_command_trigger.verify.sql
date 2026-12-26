-- Verify migration 035: Command Trigger Library tables exist.

SELECT TABLE_NAME
FROM information_schema.TABLES
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME IN (
    'cc_command_trigger',
    'cc_command_approved',
    'cc_command_trigger_history'
  )
ORDER BY TABLE_NAME;
