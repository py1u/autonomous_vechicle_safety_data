SELECT r.entity_id, r.incident_month,
       COUNT(*) AS report_versions,
       COUNT(DISTINCT r.report_id) AS distinct_reports,
       SUM(CASE WHEN r.injury_severity IN ('Serious', 'Fatality') THEN 1 ELSE 0 END) AS serious_or_fatal_versions
FROM crash_report r
WHERE (%(from_month)s IS NULL OR r.incident_month >= %(from_month)s)
  AND (%(to_month)s IS NULL OR r.incident_month < %(to_month)s)
  AND (%(severity)s IS NULL OR r.injury_severity = %(severity)s)
GROUP BY r.entity_id, r.incident_month
ORDER BY r.entity_id, r.incident_month;
