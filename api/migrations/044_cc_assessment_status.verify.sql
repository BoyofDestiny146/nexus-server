SELECT column_name, is_nullable, column_default
FROM information_schema.columns
WHERE table_name = 'ai_medical_assessment'
  AND column_name IN ('status', 'risk_level');
