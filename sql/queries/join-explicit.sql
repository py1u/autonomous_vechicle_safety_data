SELECT r.report_id, r.report_version, e.canonical_name, r.incident_month, r.injury_severity
FROM crash_report r
JOIN reporting_entity e ON e.entity_id = r.entity_id
WHERE (%(from_month)s IS NULL OR r.incident_month >= %(from_month)s)
  AND (%(to_month)s IS NULL OR r.incident_month < %(to_month)s)
  AND (%(severity)s IS NULL OR r.injury_severity = %(severity)s)
ORDER BY r.report_id, r.report_version;
