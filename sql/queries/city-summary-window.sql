WITH ranked_reports AS (
    SELECT c.report_id, c.report_version, c.entity_id, c.location_id,
           c.incident_month, c.roadway_type, c.injury_severity,
           ROW_NUMBER() OVER (PARTITION BY report_id ORDER BY report_version DESC) AS version_rank
    FROM crash_report c
)
SELECT l.state_code, l.city_name, r.roadway_type, r.injury_severity,
       COUNT(*) AS latest_report_count
FROM ranked_reports r
JOIN reporting_entity e ON r.entity_id = e.entity_id
LEFT JOIN location l ON r.location_id = l.location_id
WHERE r.version_rank = 1
  AND (%(from_month)s IS NULL OR r.incident_month >= %(from_month)s)
  AND (%(to_month)s IS NULL OR r.incident_month < %(to_month)s)
  AND (%(entity)s IS NULL OR e.canonical_name = %(entity)s)
  AND (%(state)s IS NULL OR l.state_code = %(state)s)
  AND (%(severity)s IS NULL OR r.injury_severity = %(severity)s)
GROUP BY l.state_code, l.city_name, r.roadway_type, r.injury_severity
ORDER BY latest_report_count DESC, l.state_code, l.city_name, r.roadway_type, r.injury_severity;
