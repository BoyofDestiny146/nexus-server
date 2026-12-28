-- Verify migration 039. Read-only.
SELECT COUNT(*) AS portal_information_request_table
FROM information_schema.tables
WHERE table_schema = DATABASE()
  AND table_name = 'cc_portal_information_request';
