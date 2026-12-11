"""
Database
staging data using DuckDB, then load and query the local MySQL database.
"""

# load modules
import json
import os
import re
from datetime import datetime
from pathlib import Path

import duckdb
import pymysql
from dotenv import load_dotenv

from pipeline import PREPARED_FIELDS, prepare_csv, sha256_file, write_json

ROOT = Path(__file__).resolve().parent
TABLES = ("reporting_entity", "location", "ingestion_batch", "crash_report")

# query workloads(questions I want to ask)
QUERY_QUESTIONS = {
    "entity-month": "How many latest reports does each reporting entity have by incident month?",
    "city-summary": "How do latest report counts vary by city, roadway type, and injury severity?",
    "city-summary-window": "How do latest report counts vary by city, roadway type, and injury severity? (ROW_NUMBER version)",
    "revisions": "Which reports have multiple available versions, and did their reported severity change?",
    "severity-history": "Which stored report versions have this severity in the selected month range?",
    "provenance": "Which source batch and CSV data record introduced each version of this report?",
    "join-explicit": "Retrieve stored report versions and their reporting entity using explicit JOIN syntax.",
    "join-implicit": "Retrieve the same report versions using comma/WHERE join syntax.",
    "join-no-index": "Retrieve the same joined versions with join indexes ignored for this statement.",
    "report-detail": "Inspect individual stored report versions before aggregation.",
    "report-totals": "Summarize the selected stored report versions in one aggregate row.",
    "report-groups": "Group stored report versions by reporting entity ID and incident month.",
}

# config and test the mysql connection
def connect_mysql(select_database=True):
    load_dotenv(ROOT / ".env", override=False)

    # default is "nhtsa_demo" named database
    database = os.getenv("MYSQL_DATABASE", "nhtsa_demo")

    # regex check on db naming convention
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", database):

        raise ValueError("MYSQL_DATABASE must contain only letters, digits, and underscores")

    options = {
        "host": os.getenv("MYSQL_HOST", "127.0.0.1"),
        "port": int(os.getenv("MYSQL_PORT", "3306")),
        "user": os.getenv("MYSQL_USER", "root"),
        "password": os.getenv("MYSQL_PASSWORD", ""),
        "charset": "utf8mb4",
        "cursorclass": pymysql.cursors.DictCursor,
        "autocommit": True,
    }


    if select_database:
        options["database"] = database

    connection = pymysql.connect(**options)

    with connection.cursor() as cursor:
        cursor.execute("SET SESSION time_zone = '+00:00'")
        cursor.execute(
            "SET SESSION sql_mode = 'STRICT_TRANS_TABLES,ONLY_FULL_GROUP_BY,"
            "NO_ZERO_DATE,NO_ZERO_IN_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION'"
        )

    return connection


def init_mysql(connection):
    """Create tables, add narrative metadata to older databases, and refresh the view."""
    database = os.getenv("MYSQL_DATABASE", "nhtsa_demo")
    statements = [
        statement
        for statement in (ROOT / "sql/schema.sql").read_text().split(";")
        if statement.strip()
    ]

    with connection.cursor() as cursor:
        cursor.execute(
            f"CREATE DATABASE IF NOT EXISTS `{database}` "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_as_ci"
        )
        connection.select_db(database)

        for statement in statements[:-1]:
            cursor.execute(statement)

        cursor.execute("SHOW COLUMNS FROM crash_report LIKE 'narrative'")
        narrative_added = cursor.fetchone() is None

        if narrative_added:
            cursor.execute("ALTER TABLE crash_report ADD COLUMN narrative TEXT NULL")

        cursor.execute(statements[-1])

        cursor.execute("SELECT VERSION() AS server_version, DATABASE() AS database_name")
        result = cursor.fetchone()

    return {
        **result,
        "tables": list(TABLES),
        "view": "latest_crash_report",
        "narrative_added": narrative_added,
    }


def stage_duckdb(prepared_dir, staging_path=":memory:"):
    """Import prepared records with explicit types and derive the three load datasets."""
    prepared_dir = Path(prepared_dir)
    metadata = json.loads((prepared_dir / "profile.json").read_text())
    types = {field: "VARCHAR" for field in PREPARED_FIELDS}
    types.update(
        {"source_record_number": "BIGINT", "report_version": "BIGINT", "incident_month": "DATE"}
    )
    stage = duckdb.connect(str(staging_path))

    try:
        stage.execute(
            "CREATE OR REPLACE TABLE prepared AS "
            "SELECT * FROM read_csv(?, columns=?, header=true, nullstr='')",
            [str(prepared_dir / "cleaned.csv"), types],
        )
        stage.execute(
            "CREATE OR REPLACE VIEW entities AS "
            "SELECT DISTINCT canonical_name FROM prepared ORDER BY canonical_name"
        )
        stage.execute(
            "CREATE OR REPLACE VIEW locations AS "
            "SELECT DISTINCT city_name, state_code FROM prepared "
            "WHERE city_name IS NOT NULL OR state_code IS NOT NULL "
            "ORDER BY state_code, city_name"
        )
        stage.execute("CREATE OR REPLACE VIEW reports AS SELECT * FROM prepared")

    except Exception:
        stage.close()
        raise

    return stage, metadata


def load_mysql(connection, stage, metadata, output_dir, chunk_size=500, on_chunk=None):
    """Insert prepared rows in chunks and commit one complete source-file import."""

    if chunk_size < 1:
        raise ValueError("chunk_size must be positive")

    source = metadata["source"]

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT * FROM ingestion_batch WHERE file_sha256=%s",
            (source["sha256"],),
        )
        existing = cursor.fetchone()

        if existing:
            summary = {
                "skipped": True,
                "reason": "source checksum already loaded",
                "batch_id": existing["batch_id"],
                "file_name": source["file_name"],
                "file_sha256": source["sha256"],
                "rows_read": existing["rows_read"],
                "rows_inserted": 0,
                "rows_existing": existing["rows_read"] - existing["rows_rejected"],
                "rows_rejected": existing["rows_rejected"],
                "chunk_size": chunk_size,
                "chunks_processed": 0,
                "chunks": [],
            }
            write_json(Path(output_dir) / "load_summary.json", summary)

            return summary

        connection.begin()

        try:
            cursor.execute(
                "INSERT INTO ingestion_batch(file_name,file_sha256,source_url) VALUES (%s,%s,%s)",
                (source["file_name"], source["sha256"], source["source_url"]),
            )
            batch_id = cursor.lastrowid
            entities = {}
            locations = {}

            for (name,) in stage.execute("SELECT * FROM entities").fetchall():
                cursor.execute(
                    "INSERT INTO reporting_entity(canonical_name) VALUES (%s) "
                    "ON DUPLICATE KEY UPDATE entity_id=entity_id",
                    (name,),
                )
                cursor.execute(
                    "SELECT entity_id FROM reporting_entity WHERE canonical_name=%s", (name,)
                )
                entities[name] = cursor.fetchone()["entity_id"]

            for city, state in stage.execute("SELECT * FROM locations").fetchall():
                cursor.execute(
                    "INSERT INTO location(city_name,state_code) VALUES (%s,%s) "
                    "ON DUPLICATE KEY UPDATE location_id=location_id",
                    (city, state),
                )
                cursor.execute(
                    "SELECT location_id FROM location "
                    "WHERE location_key=CONCAT(COALESCE(%s,''),'|',COALESCE(%s,''))",
                    (state, city),
                )
                locations[(city, state)] = cursor.fetchone()["location_id"]

            chunks = []
            rows_inserted = 0
            rows_existing = metadata["rows_existing"]
            projection = stage.execute("SELECT * FROM reports ORDER BY source_record_number")

            while True:
                values = projection.fetchmany(chunk_size)

                if not values:
                    break

                records = [dict(zip(PREPARED_FIELDS, row)) for row in values]
                keys = [(row["report_id"], row["report_version"]) for row in records]
                placeholders = ",".join(["(%s,%s)"] * len(keys))
                cursor.execute(
                    "SELECT report_id,report_version FROM crash_report "
                    f"WHERE (report_id,report_version) IN ({placeholders})",
                    [value for key in keys for value in key],
                )
                existing_keys = {
                    (row["report_id"], row["report_version"]) for row in cursor.fetchall()
                }
                reports = []

                for row in records:

                    if (row["report_id"], row["report_version"]) in existing_keys:
                        continue

                    report = row.copy()
                    report["entity_id"] = entities[report.pop("canonical_name")]
                    location = (report.pop("city_name"), report.pop("state_code"))
                    report["location_id"] = locations.get(location)
                    report["batch_id"] = batch_id
                    reports.append(report)

                if reports:
                    fields = list(reports[0])
                    placeholders = ",".join(["%s"] * len(fields))
                    insert = (
                        f"INSERT INTO crash_report ({','.join(fields)}) VALUES ({placeholders})"
                    )
                    cursor.executemany(
                        insert, [tuple(row[field] for field in fields) for row in reports]
                    )

                chunk = {
                    "chunk": len(chunks) + 1,
                    "rows_processed": len(records),
                    "rows_inserted": len(reports),
                    "rows_existing": len(existing_keys),
                    "first_source_record": records[0]["source_record_number"],
                    "last_source_record": records[-1]["source_record_number"],
                }
                chunks.append(chunk)
                rows_inserted += chunk["rows_inserted"]
                rows_existing += chunk["rows_existing"]

                if on_chunk:
                    on_chunk(chunk)

            summary = {
                "skipped": False,
                "batch_id": batch_id,
                "file_name": source["file_name"],
                "file_sha256": source["sha256"],
                "rows_read": metadata["rows_read"],
                "rows_inserted": rows_inserted,
                "rows_existing": rows_existing,
                "rows_rejected": metadata["rows_rejected"],
                "chunk_size": chunk_size,
                "chunks_processed": len(chunks),
                "chunks": chunks,
            }
            cursor.execute(
                "UPDATE ingestion_batch SET rows_read=%s, rows_inserted=%s, "
                "rows_existing=%s, rows_rejected=%s WHERE batch_id=%s",
                tuple(
                    summary[key]
                    for key in (
                        "rows_read",
                        "rows_inserted",
                        "rows_existing",
                        "rows_rejected",
                        "batch_id",
                    )
                ),
            )
            connection.commit()

        except Exception:
            connection.rollback()
            raise

    write_json(Path(output_dir) / "load_summary.json", summary)

    return summary


def ingest_csv(connection, path, output_dir=None, chunk_size=500, on_chunk=None):
    """Prepare a CSV, stage it with DuckDB, and load its report versions into MySQL."""
    path = Path(path)
    if output_dir:
        directory = Path(output_dir)

    else:
        directory = ROOT / "data/processed" / f"{path.stem}-{sha256_file(path)[:12]}"

    prepare_csv(path, directory)
    stage, metadata = stage_duckdb(directory)

    try:
        summary = load_mysql(connection, stage, metadata, directory, chunk_size, on_chunk)

    finally:
        stage.close()

    return {"prepared_directory": str(directory.resolve()), **summary}


def backfill_narratives(connection, stage, metadata, chunk_size=500):
    """Fill missing metadata only for versions introduced by this exact source file."""

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT batch_id FROM ingestion_batch WHERE file_sha256=%s",
            (metadata["source"]["sha256"],),
        )
        batch = cursor.fetchone()

        if not batch:
            raise ValueError("This source file has not been loaded; use ingest instead")

        rows_updated = 0
        projection = stage.execute(
            "SELECT narrative,report_id,report_version,source_record_number FROM reports "
            "WHERE narrative IS NOT NULL ORDER BY source_record_number"
        )
        connection.begin()

        try:

            while True:
                records = projection.fetchmany(chunk_size)

                if not records:
                    break

                parameters = [
                    (text, report_id, version, batch["batch_id"], ordinal)
                    for text, report_id, version, ordinal in records
                ]
                rows_updated += cursor.executemany(
                    "UPDATE crash_report SET narrative=%s WHERE report_id=%s AND report_version=%s "
                    "AND batch_id=%s AND source_record_number=%s AND narrative IS NULL",
                    parameters,
                )

            connection.commit()

        except Exception:
            connection.rollback()
            raise

    return {"batch_id": batch["batch_id"], "narratives_updated": rows_updated}


def query_parameters(name, **filters):
    params = {
        key: filters.get(key)
        for key in ("from_month", "to_month", "entity", "state", "severity", "report_id", "version")
    }

    for key in ("from_month", "to_month"):

        if params[key]:
            params[key] = datetime.strptime(params[key], "%Y-%m").date()

    if params["from_month"] and params["to_month"] and params["from_month"] >= params["to_month"]:
        raise ValueError("from-month must be before the exclusive to-month")

    if params["state"]:
        params["state"] = params["state"].strip().upper()

    if name == "severity-history" and not all(
        params[key] for key in ("severity", "from_month", "to_month")
    ):
        raise ValueError("severity-history requires --severity, --from-month, and --to-month")

    if name == "provenance" and not params["report_id"]:
        raise ValueError("provenance requires --report-id")

    return params


def run_query(connection, name, params, explain=False, analyze=False):
    if name not in QUERY_QUESTIONS:
        raise ValueError(f"Unknown saved query: {name}")

    sql = (ROOT / "sql/queries" / f"{name}.sql").read_text()
    prefix = ""

    if analyze:
        prefix = "EXPLAIN ANALYZE FORMAT=TREE "

    elif explain:
        prefix = "EXPLAIN FORMAT=TRADITIONAL "

    with connection.cursor() as cursor:
        cursor.execute(prefix + sql, params)
        rows = cursor.fetchall()

    return rows


def database_summary(connection):
    counts = {}

    with connection.cursor() as cursor:

        for table in (*TABLES, "latest_crash_report"):
            cursor.execute(f"SELECT COUNT(*) AS n FROM {table}")
            counts[table] = cursor.fetchone()["n"]

        cursor.execute("SELECT VERSION() AS server_version, DATABASE() AS database_name")
        result = cursor.fetchone()
        cursor.execute(
            "SELECT COALESCE(SUM(DATA_LENGTH),0) AS approximate_data_bytes, "
            "COALESCE(SUM(INDEX_LENGTH),0) AS approximate_index_bytes "
            "FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() "
            "AND TABLE_NAME IN ('reporting_entity','location','ingestion_batch','crash_report')"
        )
        sizes = {key: int(value) for key, value in cursor.fetchone().items()}

    return {
        **result,
        "exact_counts": counts,
        **sizes,
        "count_unit": "stored report versions; latest_crash_report counts distinct report IDs",
    }


def schema_details(connection, table=None):
    if table is not None and table not in (*TABLES, "latest_crash_report"):
        raise ValueError("Unknown table; choose " + ", ".join(TABLES))

    result = []

    with connection.cursor() as cursor:

        for name in [table] if table else [*TABLES, "latest_crash_report"]:
            object_type = "VIEW" if name == "latest_crash_report" else "TABLE"
            cursor.execute(f"SHOW CREATE {object_type} {name}")
            result.append(cursor.fetchone())

    return result
