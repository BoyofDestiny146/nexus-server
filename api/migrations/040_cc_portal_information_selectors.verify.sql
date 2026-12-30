-- Verify migration 040. Read-only.
SELECT COUNT(*) AS portal_information_selector_columns
FROM information_schema.columns
WHERE table_schema = DATABASE()
  AND table_name = 'cc_portal_information_request'
  AND column_name IN ('metric', 'sensor_type', 'device_id');
