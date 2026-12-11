SELECT v.report_id, v.available_versions, v.first_version, v.latest_version,
       e.canonical_name, first.injury_severity AS first_severity, last.injury_severity AS latest_severity,
       NOT (first.injury_severity <=> last.injury_severity) AS severity_changed
FROM (SELECT report_id, MIN(report_version) AS first_version, MAX(report_version) AS latest_version,
             COUNT(*) AS available_versions
      FROM crash_report GROUP BY report_id HAVING COUNT(*) > 1) v
JOIN crash_report first ON first.report_id = v.report_id AND first.report_version = v.first_version
JOIN crash_report last ON last.report_id = v.report_id AND last.report_version = v.latest_version
JOIN reporting_entity e ON last.entity_id = e.entity_id
WHERE (%(entity)s IS NULL OR e.canonical_name = %(entity)s)
  AND (%(from_month)s IS NULL OR last.incident_month >= %(from_month)s)
  AND (%(to_month)s IS NULL OR last.incident_month < %(to_month)s)
ORDER BY v.report_id;
