-- Verify migration 036: master trigger library tables exist.

SELECT TABLE_NAME
FROM information_schema.TABLES
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME IN (
    'cc_trigger_library',
    'cc_trigger_library_item',
    'cc_trigger_library_revision',
    'cc_agent_trigger',
    'cc_trigger_assignment',
    'cc_trigger_override',
    'cc_trigger_assignment_history'
  )
ORDER BY TABLE_NAME;
