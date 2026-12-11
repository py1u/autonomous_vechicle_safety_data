-- table 1: reporting_entity
CREATE TABLE IF NOT EXISTS reporting_entity (
    -- fields/attributes
    entity_id      INT UNSIGNED NOT NULL AUTO_INCREMENT,
    canonical_name VARCHAR(150) NOT NULL,

    -- indexes
    PRIMARY KEY (entity_id),
    UNIQUE KEY uq_entity_name (canonical_name),

    -- constraints
    CONSTRAINT ck_entity_name CHECK (CHAR_LENGTH(TRIM(canonical_name)) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_ci;


-- table 2: location
CREATE TABLE IF NOT EXISTS location (
    -- fields/attributes
    location_id  INT UNSIGNED NOT NULL AUTO_INCREMENT,
    city_name    VARCHAR(120) NULL,
    state_code   CHAR(2) CHARACTER SET ascii COLLATE ascii_bin NULL,
    location_key VARCHAR(123) GENERATED ALWAYS AS
        (CONCAT(COALESCE(state_code, ''), '|', COALESCE(city_name, ''))) STORED,

    -- indexes
    PRIMARY KEY (location_id),
    UNIQUE KEY uq_location_key (location_key),

    -- constraints
    CONSTRAINT ck_location_known CHECK (city_name IS NOT NULL OR state_code IS NOT NULL),
    CONSTRAINT ck_city_name CHECK (city_name IS NULL OR (CHAR_LENGTH(TRIM(city_name)) > 0 AND LOCATE('|', city_name) = 0)),
    CONSTRAINT ck_state_code CHECK (state_code IS NULL OR state_code IN
        ('AL','AK','AZ','AR','CA','CO','CT','DE','DC','FL','GA','HI','ID','IL','IN','IA','KS','KY','LA','ME',
         'MD','MA','MI','MN','MS','MO','MT','NE','NV','NH','NJ','NM','NY','NC','ND','OH','OK','OR','PA','RI',
         'SC','SD','TN','TX','UT','VT','VA','WA','WV','WI','WY','PR','GU','AS','MP','VI'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_ci;


-- table 3: ingestion_batch
CREATE TABLE IF NOT EXISTS ingestion_batch (
    -- fields/attributes
    batch_id      INT UNSIGNED NOT NULL AUTO_INCREMENT,
    file_name     VARCHAR(255) NOT NULL,
    file_sha256   CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    source_url    VARCHAR(2048) NULL,
    loaded_at     TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    rows_read     INT UNSIGNED NOT NULL DEFAULT 0,
    rows_inserted INT UNSIGNED NOT NULL DEFAULT 0,
    rows_existing INT UNSIGNED NOT NULL DEFAULT 0,
    rows_rejected INT UNSIGNED NOT NULL DEFAULT 0,

    -- indexes
    PRIMARY KEY (batch_id),
    UNIQUE KEY uq_batch_checksum (file_sha256),

    -- constraints
    CONSTRAINT ck_batch_counts CHECK (rows_read = rows_inserted + rows_existing + rows_rejected),
    CONSTRAINT ck_batch_checksum CHECK (REGEXP_LIKE(file_sha256, '^[0-9a-f]{64}$'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_ci;


-- table 4: crash_report
CREATE TABLE IF NOT EXISTS crash_report (
    -- fields/attributes
    report_id            VARCHAR(64) COLLATE utf8mb4_0900_bin NOT NULL,
    report_version       INT UNSIGNED NOT NULL,
    entity_id            INT UNSIGNED NOT NULL,
    location_id          INT UNSIGNED NULL,
    batch_id             INT UNSIGNED NOT NULL,
    source_record_number INT UNSIGNED NOT NULL,
    same_incident_id     VARCHAR(64) NULL,
    incident_month       DATE NULL,
    report_type          VARCHAR(40) NULL,
    roadway_type         VARCHAR(60) NULL,
    injury_severity      VARCHAR(80) NULL,
    automation_system    VARCHAR(40) NULL,
    engagement_status    VARCHAR(40) NULL,
    narrative            TEXT NULL,

    -- indexes
    PRIMARY KEY (report_id, report_version),
    KEY ix_report_entity (entity_id),
    KEY ix_report_location (location_id),
    KEY ix_report_batch (batch_id),

    -- constraints (foreign keys)
    CONSTRAINT fk_report_entity FOREIGN KEY (entity_id) REFERENCES reporting_entity (entity_id),
    CONSTRAINT fk_report_location FOREIGN KEY (location_id) REFERENCES location (location_id),
    CONSTRAINT fk_report_batch FOREIGN KEY (batch_id) REFERENCES ingestion_batch (batch_id),

    -- constraints (checks)
    CONSTRAINT ck_report_id CHECK (CHAR_LENGTH(TRIM(report_id)) > 0),
    CONSTRAINT ck_report_version CHECK (report_version > 0),
    CONSTRAINT ck_source_record CHECK (source_record_number > 0),
    CONSTRAINT ck_incident_month CHECK (incident_month IS NULL OR DAYOFMONTH(incident_month) = 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_ci;


-- view 1: latest_crash_report
CREATE OR REPLACE VIEW latest_crash_report AS
SELECT
    r.report_id            AS report_id,
    r.report_version       AS report_version,
    r.entity_id            AS entity_id,
    r.location_id          AS location_id,
    r.batch_id             AS batch_id,
    r.source_record_number AS source_record_number,
    r.same_incident_id     AS same_incident_id,
    r.incident_month       AS incident_month,
    r.report_type          AS report_type,
    r.roadway_type         AS roadway_type,
    r.injury_severity      AS injury_severity,
    r.automation_system    AS automation_system,
    r.engagement_status    AS engagement_status,
    r.narrative            AS narrative
FROM crash_report r
JOIN (
    SELECT
        report_id           AS report_id,
        MAX(report_version) AS report_version
    FROM crash_report
    GROUP BY report_id
) m
  ON r.report_id = m.report_id
 AND r.report_version = m.report_version;
