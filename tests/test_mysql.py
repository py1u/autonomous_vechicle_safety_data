"""Opt-in checks against real MySQL; each test owns a fresh temporary database."""

import json
import os
import uuid
from statistics import median

import pymysql
import pytest
from typer.testing import CliRunner

import benchmark
from analysis import analyze_queries, save_analysis
from cli import app
from database import (
    connect_mysql,
    database_summary,
    backfill_narratives,
    init_mysql,
    ingest_csv,
    load_mysql,
    query_parameters,
    run_query,
    stage_duckdb,
)
from pipeline import prepare_csv
from experiments import run_showcase

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.skipif(
        os.getenv("NHTSA_TEST_MYSQL") != "1",
        reason="set NHTSA_TEST_MYSQL=1 for real MySQL integration tests",
    ),
]


@pytest.fixture
def mysql_db(monkeypatch):
    name = "nhtsa_test_" + uuid.uuid4().hex[:12]
    monkeypatch.setenv("MYSQL_DATABASE", name)

    with connect_mysql(False) as connection:

        try:
            init_mysql(connection)
            yield connection

        finally:
            # This random database was created above exclusively for this test.

            with connection.cursor() as cursor:
                cursor.execute(f"DROP DATABASE `{name}`")


def load_fixture(connection, source_csv, tmp_path, rows, name="input.csv"):
    source = source_csv(rows, name)
    out = tmp_path / (name + ".prepared")
    prepare_csv(source, out)
    stage, metadata = stage_duckdb(out)

    try:

        return load_mysql(connection, stage, metadata, out)

    finally:
        stage.close()


def test_revisions_latest_filters_repeat_load_and_constraints(mysql_db, source_csv, tmp_path):
    rows = [
        {},
        {"Report Version": "2", "Highest Injury Severity Alleged": "Minor"},
        {"Report ID": "R-2", "City": "", "State": "CA"},
        {"Report ID": "R-3", "City": "", "State": "CA"},
    ]
    first = load_fixture(mysql_db, source_csv, tmp_path, rows)
    assert first["rows_inserted"] == 4
    assert init_mysql(mysql_db)["view"] == "latest_crash_report"
    assert load_fixture(mysql_db, source_csv, tmp_path, rows)["skipped"]
    summary = database_summary(mysql_db)
    assert summary["exact_counts"]["crash_report"] == 4
    assert summary["exact_counts"]["latest_crash_report"] == 3
    assert summary["exact_counts"]["location"] == 2
    result = run_query(
        mysql_db, "city-summary", query_parameters("city-summary", severity="Serious")
    )
    assert (
        sum(r["latest_report_count"] for r in result) == 2
    )  # R-1's older Serious version excluded.
    revisions = run_query(mysql_db, "revisions", query_parameters("revisions"))
    assert len(revisions) == 1 and revisions[0]["severity_changed"] == 1

    for sql in (
        "UPDATE crash_report SET report_version=0 WHERE report_id='R-2'",
        "UPDATE crash_report SET incident_month='2024-01-02' WHERE report_id='R-2'",
        "UPDATE crash_report SET entity_id=4294967295 WHERE report_id='R-2'",
        "UPDATE crash_report SET source_record_number=0 WHERE report_id='R-2'",
    ):

        with mysql_db.cursor() as cursor, pytest.raises(pymysql.MySQLError):
            cursor.execute(sql)


def test_unexpected_load_failure_rolls_back_every_table(mysql_db, source_csv, tmp_path):
    out = tmp_path / "prepared"
    prepare_csv(source_csv([{}]), out)
    stage, metadata = stage_duckdb(out)

    try:
        stage.execute(
            "UPDATE prepared SET report_version=0"
        )  # Force a database error after parent insertion.

        with pytest.raises(pymysql.MySQLError):
            load_mysql(mysql_db, stage, metadata, out)

    finally:
        stage.close()

    assert all(count == 0 for count in database_summary(mysql_db)["exact_counts"].values())


@pytest.mark.parametrize("initially_present", [False, True])
def test_benchmark_success_restores_index(mysql_db, source_csv, tmp_path, initially_present):
    load_fixture(mysql_db, source_csv, tmp_path, [{}, {"Report ID": "R-2"}])

    if initially_present:

        with mysql_db.cursor() as cursor:
            cursor.execute(benchmark.CREATE_INDEX)

    original = benchmark.index_state(mysql_db)
    result = benchmark.benchmark_index(
        mysql_db,
        {"severity": "Serious", "from_month": "2024-01", "to_month": "2024-02"},
        tmp_path / "benchmark",
        2,
    )
    assert result["success"] and result["results_equal"] and result["index_restored"]
    assert benchmark.index_state(mysql_db) == original


@pytest.mark.parametrize("initially_present", [False, True])
def test_benchmark_failure_restores_index(
    mysql_db, source_csv, tmp_path, monkeypatch, initially_present
):
    load_fixture(mysql_db, source_csv, tmp_path, [{}])

    if initially_present:

        with mysql_db.cursor() as cursor:
            cursor.execute(benchmark.CREATE_INDEX)

    original = benchmark.index_state(mysql_db)
    measure = benchmark.measure_query

    def fail_indexed(connection, sql, params, repeats):
        if benchmark.index_state(connection) is not None:
            raise RuntimeError("simulated failure after index creation")

        return measure(connection, sql, params, repeats)

    monkeypatch.setattr(benchmark, "measure_query", fail_indexed)

    with pytest.raises(RuntimeError, match="simulated failure"):
        benchmark.benchmark_index(
            mysql_db,
            {"severity": "Serious", "from_month": "2024-01", "to_month": "2024-02"},
            tmp_path / "benchmark",
            2,
        )

    assert benchmark.index_state(mysql_db) == original


def test_compare_queries_preserves_latest_filters_and_raw_plans(mysql_db, source_csv, tmp_path):
    load_fixture(
        mysql_db,
        source_csv,
        tmp_path,
        [
            {},
            {"Report Version": "2", "Highest Injury Severity Alleged": "Minor"},
            {"Report ID": "R-2", "City": ""},
            {"Report ID": "R-3", "State": "AZ"},
        ],
    )
    report = analyze_queries(
        mysql_db,
        ["city-summary", "city-summary-window"],
        {"state": "CA", "severity": "Serious"},
        repeats=2,
    )
    save_analysis(report, tmp_path / "analysis", limit=1)

    assert report["ordered_results_equal"]
    assert report["plan_source"] == "MySQL"
    assert report["summary_engine"] == "DuckDB"
    assert report["queries"][0]["results"][0]["city_name"] is None
    assert report["queries"][0]["results"][0]["latest_report_count"] == 1

    for query, summary in zip(report["queries"], report["summary"]):
        assert summary["median_ms"] == pytest.approx(median(query["durations_seconds"]) * 1000)
        assert query["operators"]
        assert summary["runs"] == 2

    raw_plan = (tmp_path / "analysis/01-city-summary-analyze.txt").read_text()
    assert raw_plan == report["queries"][0]["explain_analyze"]
    assert "actual time=" in raw_plan

    different = analyze_queries(mysql_db, ["city-summary", "entity-month"], {}, repeats=1)
    assert not different["ordered_results_equal"]


@pytest.mark.parametrize(
    "plan,output_format",
    [
        ("explain", "raw"),
        ("analyze", "table"),
        ("both", "both"),
    ],
)
def test_analyze_cli_formats_and_complete_json(mysql_db, source_csv, tmp_path, plan, output_format):
    load_fixture(mysql_db, source_csv, tmp_path, [{}, {"Report ID": "R-2", "City": "Los Angeles"}])
    directory = tmp_path / "analysis"
    directory.mkdir()
    (directory / "01-city-summary-explain.txt").write_text("old plan")
    (directory / "01-city-summary-analyze.txt").write_text("old plan")
    result = CliRunner().invoke(
        app,
        [
            "analyze",
            "city-summary",
            "--state",
            "CA",
            "--plan",
            plan,
            "--format",
            output_format,
            "--limit",
            "1",
            "--repeats",
            "1",
            "--out",
            str(directory),
        ],
    )

    assert result.exit_code == 0, result.output
    report = json.loads((directory / "analysis.json").read_text())
    assert len(report["queries"]) == 1
    assert len(report["queries"][0]["results"]) == 2
    assert (directory / "analysis.txt").exists()
    assert (directory / "01-city-summary-explain.txt").exists() == (plan != "analyze")
    assert (directory / "01-city-summary-analyze.txt").exists() == (plan != "explain")

    if output_format == "raw":
        assert "Raw EXPLAIN FORMAT=TRADITIONAL" in result.output

    else:
        assert "Rows/loop" in result.output
        assert "first 1 of 2 rows" in result.output


def test_showcase_grouping_reconciles_different_grains(mysql_db, source_csv, tmp_path):
    load_fixture(
        mysql_db,
        source_csv,
        tmp_path,
        [
            {},
            {
                "Report ID": "R-2",
                "Incident Date": "FEB-2024",
                "Highest Injury Severity Alleged": "Minor",
            },
            {"Report ID": "R-3", "Incident Date": "", "Reporting Entity": "Second company"},
        ],
    )
    report = run_showcase(mysql_db, "grouping", {}, tmp_path / "grouping", repeats=1)

    assert report["group_counts_reconcile"]
    assert [row["input versions"] for row in report["granularity"]] == [3, 3, 3]
    assert [row["output rows"] for row in report["granularity"]] == [3, 1, 3]
    assert report["queries"][1]["results"][0]["serious_or_fatal_versions"] == 2
    assert not report["ordered_results_equal"]
    assert "median_ratio_first_over_second" not in report
    assert any(row["aggregates"] > 0 for row in report["observed_strategies"])

    filtered = run_showcase(
        mysql_db, "grouping", {"severity": "Minor"}, tmp_path / "filtered", repeats=1
    )
    assert filtered["group_counts_reconcile"]
    assert [row["input versions"] for row in filtered["granularity"]] == [1, 1, 1]


def test_showcase_join_variants_are_equivalent(mysql_db, source_csv, tmp_path):
    load_fixture(
        mysql_db,
        source_csv,
        tmp_path,
        [
            {},
            {"Report ID": "R-2", "Reporting Entity": "Second company"},
            {"Report ID": "R-3"},
        ],
    )
    report = run_showcase(mysql_db, "joins", {}, tmp_path / "joins", repeats=1)

    assert report["ordered_results_equal"]
    assert len(report["queries"]) == 3
    assert all(query["returned_rows"] == 3 for query in report["queries"])
    assert "IGNORE INDEX" in report["queries"][2]["sql"]
    assert isinstance(report["join_contrast_observed"], bool)


def test_showcase_cli_all_exports_each_topic(mysql_db, source_csv, tmp_path):
    load_fixture(
        mysql_db,
        source_csv,
        tmp_path,
        [
            {"Incident Date": "JAN-2024"},
            {"Report ID": "R-2", "Reporting Entity": "Second company"},
        ],
    )
    directory = tmp_path / "showcase"
    result = CliRunner().invoke(
        app,
        [
            "showcase",
            "all",
            "--format",
            "table",
            "--repeats",
            "1",
            "--out",
            str(directory),
            "--from-month",
            "2024-01",
            "--to-month",
            "2024-03",
        ],
    )

    assert result.exit_code == 0, result.output

    for topic in ("index", "joins", "grouping"):
        report = json.loads((directory / topic / "analysis.json").read_text())
        assert report["topic"] == topic
        assert (directory / topic / "analysis.txt").exists()
        assert (directory / topic / f"01-{report['queries'][0]['name']}-analyze.txt").exists()

    index_report = json.loads((directory / "index/analysis.json").read_text())
    assert index_report["index_restored"]
    assert index_report["ordered_results_equal"]
    assert benchmark.index_state(mysql_db) is None


def test_chunked_import_has_one_audit_row_and_shared_provenance(mysql_db, source_csv, tmp_path):
    source = source_csv([{"Report ID": f"R-{number}"} for number in range(1, 8)])
    chunks = []
    result = ingest_csv(
        mysql_db, source, tmp_path / "prepared", chunk_size=3, on_chunk=chunks.append
    )

    assert result["rows_inserted"] == 7
    assert result["chunks_processed"] == 3
    assert [chunk["rows_processed"] for chunk in chunks] == [3, 3, 1]
    assert [chunk["first_source_record"] for chunk in chunks] == [1, 4, 7]
    assert [chunk["last_source_record"] for chunk in chunks] == [3, 6, 7]

    with mysql_db.cursor() as cursor:
        cursor.execute("SELECT * FROM ingestion_batch")
        batches = cursor.fetchall()
        assert len(batches) == 1
        assert batches[0]["rows_read"] == batches[0]["rows_inserted"] == 7
        cursor.execute("SELECT DISTINCT batch_id FROM crash_report")
        assert cursor.fetchall() == [{"batch_id": result["batch_id"]}]


def test_second_csv_adds_batch_skips_existing_keys_and_keeps_first_provenance(
    mysql_db, source_csv, tmp_path
):
    original = source_csv([{}, {"Report ID": "R-2"}], "original.csv")
    first = ingest_csv(mysql_db, original, tmp_path / "first", chunk_size=1)
    uploaded = source_csv(
        [
            {"Highest Injury Severity Alleged": "Fatality"},
            {"Report Version": "2", "Highest Injury Severity Alleged": "Minor"},
            {"Report ID": "R-3"},
            {"Report ID": "R-3"},
            {"Report ID": ""},
        ],
        "uploaded.csv",
    )
    second = ingest_csv(mysql_db, uploaded, tmp_path / "second", chunk_size=2)

    assert (
        second["rows_read"],
        second["rows_inserted"],
        second["rows_existing"],
        second["rows_rejected"],
    ) == (5, 2, 2, 1)
    assert second["batch_id"] != first["batch_id"]
    assert second["chunks_processed"] == 2
    counts = database_summary(mysql_db)["exact_counts"]
    assert counts["ingestion_batch"] == 2
    assert counts["crash_report"] == 4
    assert counts["latest_crash_report"] == 3

    with mysql_db.cursor() as cursor:
        cursor.execute(
            "SELECT report_version, batch_id, source_record_number, injury_severity FROM crash_report WHERE report_id='R-1' ORDER BY report_version"
        )
        versions = cursor.fetchall()
        assert versions[0]["batch_id"] == first["batch_id"]
        assert versions[0]["injury_severity"] == "Serious"
        assert versions[1]["batch_id"] == second["batch_id"]
        assert versions[1]["source_record_number"] == 2

    repeated = ingest_csv(mysql_db, uploaded, tmp_path / "second", chunk_size=1)
    assert repeated["skipped"]
    assert repeated["rows_inserted"] == repeated["chunks_processed"] == 0
    assert repeated["rows_existing"] == 4

    with mysql_db.cursor() as cursor:
        cursor.execute(
            "SELECT rows_inserted,rows_existing,rows_rejected FROM ingestion_batch WHERE batch_id=%s",
            (second["batch_id"],),
        )
        assert cursor.fetchone() == {"rows_inserted": 2, "rows_existing": 2, "rows_rejected": 1}


def test_later_chunk_failure_rolls_back_the_entire_file(mysql_db, source_csv, tmp_path):
    directory = tmp_path / "prepared"
    prepare_csv(source_csv([{}, {"Report ID": "R-2"}]), directory)
    stage, metadata = stage_duckdb(directory)
    chunks = []

    try:
        stage.execute("UPDATE prepared SET report_version=0 WHERE report_id='R-2'")

        with pytest.raises(pymysql.MySQLError):
            load_mysql(mysql_db, stage, metadata, directory, chunk_size=1, on_chunk=chunks.append)

    finally:
        stage.close()

    assert len(chunks) == 1
    assert chunks[0]["rows_inserted"] == 1
    assert all(count == 0 for count in database_summary(mysql_db)["exact_counts"].values())


def test_ingest_cli_prepares_chunks_and_records_the_file(mysql_db, source_csv, tmp_path):
    source = source_csv(
        [*[{"Report ID": f"R-{number}"} for number in range(1, 6)], {"Report ID": ""}]
    )
    directory = tmp_path / "uploaded"
    result = CliRunner().invoke(
        app, ["ingest", str(source), "--chunk-size", "2", "--out", str(directory)]
    )

    assert result.exit_code == 0, result.output
    assert "Chunk 1" in result.output and "Chunk 3" in result.output
    summary = json.loads((directory / "load_summary.json").read_text())
    assert summary["rows_inserted"] == 5
    assert summary["rows_rejected"] == 1
    assert summary["chunks_processed"] == 3
    assert (directory / "rejected_rows.csv").exists()

    with mysql_db.cursor() as cursor:
        cursor.execute(
            "SELECT file_name,rows_read,rows_inserted,rows_existing,rows_rejected FROM ingestion_batch"
        )
        assert cursor.fetchone() == {
            "file_name": source.name,
            "rows_read": 6,
            "rows_inserted": 5,
            "rows_existing": 0,
            "rows_rejected": 1,
        }


def test_ingest_preserves_narrative_text_and_keeps_it_out_of_workload_results(
    mysql_db, source_csv, tmp_path
):
    narrative = '  Reported vehicle "stopped", then moved.\n\nSecond paragraph: café.  ' + (
        "detail " * 800
    )
    source = source_csv(
        [
            {"Narrative": narrative},
            {"Report ID": "R-2", "Narrative": " \n\t "},
        ]
    )
    ingest_csv(mysql_db, source, tmp_path / "prepared", chunk_size=1)

    with mysql_db.cursor() as cursor:
        cursor.execute("SELECT narrative FROM crash_report ORDER BY report_id")
        assert cursor.fetchall() == [{"narrative": narrative}, {"narrative": None}]
        cursor.execute("SELECT narrative FROM latest_crash_report WHERE report_id='R-1'")
        assert cursor.fetchone()["narrative"] == narrative
        cursor.execute("SHOW COLUMNS FROM crash_report LIKE 'narrative'")
        column = cursor.fetchone()
        assert column["Type"] == "text" and column["Null"] == "YES"

    rows = run_query(mysql_db, "report-detail", query_parameters("report-detail"))
    assert all("narrative" not in row for row in rows)


def test_existing_schema_upgrade_and_narrative_backfill_preserve_provenance(
    mysql_db, source_csv, tmp_path
):
    original = source_csv(
        [
            {"Narrative": "Original report description.\nSecond line."},
            {"Report ID": "R-2", "Narrative": "Second original description."},
        ],
        "original.csv",
    )
    first = ingest_csv(mysql_db, original, tmp_path / "original")
    later = source_csv(
        [
            {"Narrative": "Changed wording in an overlapping file."},
            {"Report ID": "R-3", "Narrative": "A newly introduced report."},
        ],
        "later.csv",
    )
    second = ingest_csv(mysql_db, later, tmp_path / "later")
    before = database_summary(mysql_db)["exact_counts"]

    with mysql_db.cursor() as cursor:
        cursor.execute("DROP VIEW latest_crash_report")
        cursor.execute("ALTER TABLE crash_report DROP COLUMN narrative")

    assert init_mysql(mysql_db)["narrative_added"]
    assert not init_mysql(mysql_db)["narrative_added"]

    with mysql_db.cursor() as cursor:
        cursor.execute(
            "UPDATE crash_report SET narrative='Existing metadata' WHERE report_id='R-2'"
        )

    for directory, expected in [
        (tmp_path / "later", 1),
        (tmp_path / "original", 1),
        (tmp_path / "original", 0),
    ]:
        stage, metadata = stage_duckdb(directory)

        try:
            assert (
                backfill_narratives(mysql_db, stage, metadata, chunk_size=1)["narratives_updated"]
                == expected
            )

        finally:
            stage.close()

    assert database_summary(mysql_db)["exact_counts"] == before

    with mysql_db.cursor() as cursor:
        cursor.execute("SELECT report_id,batch_id,narrative FROM crash_report ORDER BY report_id")
        assert cursor.fetchall() == [
            {
                "report_id": "R-1",
                "batch_id": first["batch_id"],
                "narrative": "Original report description.\nSecond line.",
            },
            {"report_id": "R-2", "batch_id": first["batch_id"], "narrative": "Existing metadata"},
            {
                "report_id": "R-3",
                "batch_id": second["batch_id"],
                "narrative": "A newly introduced report.",
            },
        ]
        cursor.execute(
            "SELECT rows_read,rows_inserted,rows_existing FROM ingestion_batch ORDER BY batch_id"
        )
        assert cursor.fetchall() == [
            {"rows_read": 2, "rows_inserted": 2, "rows_existing": 0},
            {"rows_read": 2, "rows_inserted": 1, "rows_existing": 1},
        ]
