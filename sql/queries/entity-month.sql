SELECT e.canonical_name, r.incident_month, COUNT(*) AS latest_report_count
FROM latest_crash_report r
JOIN reporting_entity e ON r.entity_id = e.entity_id
WHERE (%(from_month)s IS NULL OR r.incident_month >= %(from_month)s)
  AND (%(to_month)s IS NULL OR r.incident_month < %(to_month)s)
  AND (%(entity)s IS NULL OR e.canonical_name = %(entity)s)
GROUP BY e.entity_id, e.canonical_name, r.incident_month
ORDER BY r.incident_month, e.canonical_name;
