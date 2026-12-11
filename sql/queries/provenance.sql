SELECT r.report_id, r.report_version, e.canonical_name, r.source_record_number,
       b.batch_id, b.file_name, b.file_sha256, b.source_url, b.loaded_at
FROM crash_report r
JOIN ingestion_batch b ON r.batch_id = b.batch_id
JOIN reporting_entity e ON r.entity_id = e.entity_id
WHERE r.report_id = %(report_id)s
  AND (%(version)s IS NULL OR r.report_version = %(version)s)
ORDER BY r.report_version;
