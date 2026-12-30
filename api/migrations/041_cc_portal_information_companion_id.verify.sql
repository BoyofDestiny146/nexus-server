SELECT column_name, character_maximum_length
FROM information_schema.columns
WHERE table_name = 'cc_portal_information_request'
  AND column_name = 'companion_id'
  AND character_maximum_length = 64;
