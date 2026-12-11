SELECT r.report_id, r.report_version, r.entity_id, r.incident_month, r.injury_severity
FROM crash_report r
WHERE (%(from_month)s IS NULL OR r.incident_month >= %(from_month)s)
  AND (%(to_month)s IS NULL OR r.incident_month < %(to_month)s)
  AND (%(severity)s IS NULL OR r.injury_severity = %(severity)s)
ORDER BY r.entity_id, r.incident_month, r.report_id, r.report_version;
