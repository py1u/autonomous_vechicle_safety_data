SELECT report_id, report_version, entity_id, incident_month, injury_severity
FROM crash_report
WHERE injury_severity = %(severity)s
  AND incident_month >= %(from_month)s
  AND incident_month < %(to_month)s
ORDER BY incident_month, report_id, report_version;
