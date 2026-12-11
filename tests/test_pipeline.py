import csv
import json
from datetime import date

import pytest
from typer.testing import CliRunner

from cli import app
from database import query_parameters, stage_duckdb
from pipeline import parse_month, prepare_csv, profile_csv, sha256_file


def test_transform_and_typed_stage(source_csv, tmp_path):
    source = source_csv(
        [
            {
                "Reporting Entity": "  Demo,  Inc.\n",
                "City": "  San   Fancisco ",
                "Report Version": "02",
                "Incident Date": "jun-2025",
                "Narrative": "comma, quoted text\nand an embedded newline",
            },
            {"Report ID": "R-2", "City": "", "Incident Date": "", "State": "ca"},
            {
                "Report ID": "R-3",
                "City": "Unknown",
                "State": "Unknown",
                "Incident Date - Unknown": "Y",
            },
        ]
    )
    checksum = sha256_file(source)
    manifest = prepare_csv(source, tmp_path / "prepared")
    assert manifest["rows_read"] == manifest["rows_cleaned"] == 3
    assert checksum == sha256_file(source)
    stage, _ = stage_duckdb(tmp_path / "prepared")

    try:
        rows = stage.execute(
            "SELECT canonical_name,city_name,state_code,report_version,incident_month FROM reports ORDER BY source_record_number"
        ).fetchall()
        assert rows[0] == ("Demo, Inc.", "San Francisco", "CA", 2, date(2025, 6, 1))
        assert rows[1][1:3] == (None, "CA")
        assert rows[2][1:3] == (None, None)
        assert rows[2][-1] is None
        assert stage.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 2
        assert (
            stage.execute("SELECT narrative FROM reports WHERE source_record_number=1").fetchone()[
                0
            ]
            == "comma, quoted text\nand an embedded newline"
        )
        assert (
            stage.execute("SELECT narrative FROM reports WHERE source_record_number=2").fetchone()[
                0
            ]
            is None
        )

    finally:
        stage.close()


@pytest.mark.parametrize(
    "value,expected",
    [("Jun-2025", date(2025, 6, 1)), ("JUN-2025", date(2025, 6, 1)), ("Unknown", None), ("", None)],
)
def test_month_formats(value, expected):
    assert parse_month(value) == expected


@pytest.mark.parametrize(
    "overrides",
    [
        {"Report Version": "0"},
        {"Report Version": "1.5"},
        {"Incident Date": "BAD-DATE"},
        {"Reporting Entity": ""},
        {"Report ID": ""},
    ],
)
def test_invalid_rows_rejected_with_ordinals(source_csv, tmp_path, overrides):
    manifest = prepare_csv(source_csv([overrides]), tmp_path / "prepared")
    assert manifest["rows_rejected"] == 1

    with (tmp_path / "prepared/rejected_rows.csv").open() as stream:
        rows = list(csv.DictReader(stream))

    assert rows[0]["source_record_number"] == "1"
    assert rows[0]["reason"]


def test_duplicates_and_conflicting_group(source_csv, tmp_path):
    source = source_csv(
        [
            {},
            {},
            {"Report ID": "conflict"},
            {"Report ID": "conflict", "Highest Injury Severity Alleged": "Minor"},
            {"Report ID": "R-1", "Report Version": "2"},
        ]
    )
    p = prepare_csv(source, tmp_path / "prepared")
    assert (p["rows_read"], p["rows_cleaned"], p["rows_existing"], p["rows_rejected"]) == (
        5,
        2,
        1,
        2,
    )


def test_unknown_category_preserved(source_csv, tmp_path):
    source = source_csv([{"Roadway Type": "Unknown", "Highest Injury Severity Alleged": "Unknown"}])
    prepare_csv(source, tmp_path / "prepared")
    stage, _ = stage_duckdb(tmp_path / "prepared")
    assert stage.execute("SELECT roadway_type,injury_severity FROM reports").fetchone() == (
        "Unknown",
        "Unknown",
    )
    stage.close()


def test_optional_engagement_header_and_missing_required(source_csv, tmp_path):
    source = source_csv([{}])
    source.write_text(
        source.read_text(encoding="utf-8-sig").replace(
            "Engagement Status", "Archived Engagement Field"
        )
    )
    assert profile_csv(source)["missing_optional_headers"] == ["Engagement Status"]
    source.write_text(source.read_text().replace("Report ID", "Wrong ID"))

    with pytest.raises(ValueError, match="headers"):
        profile_csv(source)


@pytest.mark.parametrize(
    "filters", [{"from_month": "2025-06", "to_month": "2024-01"}, {"from_month": "2025-13"}]
)
def test_invalid_date_filters(filters):
    with pytest.raises(ValueError):
        query_parameters("city-summary", **filters)


def test_cli_error_and_json(source_csv, tmp_path):
    runner = CliRunner()
    assert runner.invoke(app, ["--help"]).exit_code == 0
    result = runner.invoke(
        app, ["prepare", str(source_csv([{}])), "--out", str(tmp_path / "prepared")]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["rows_cleaned"] == 1
    result = runner.invoke(app, ["query", "../../arbitrary"])
    assert result.exit_code == 1
    assert "Unknown query" in result.output


def test_empty_stage_and_rebuildable_persistent_stage(source_csv, tmp_path):
    out = tmp_path / "prepared"
    prepare_csv(source_csv([{"Report Version": "0"}]), out)

    for _ in range(2):
        stage, metadata = stage_duckdb(out, tmp_path / "stage.duckdb")
        assert stage.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 0
        assert metadata["rows_rejected"] == 1
        stage.close()


def test_narrative_header_is_optional_metadata(source_csv, tmp_path):
    source = source_csv([{}])
    source.write_text(
        source.read_text(encoding="utf-8-sig").replace("Narrative", "Unused Description")
    )
    prepare_csv(source, tmp_path / "prepared")
    stage, metadata = stage_duckdb(tmp_path / "prepared")

    try:
        assert metadata["missing_optional_headers"] == ["Narrative"]
        assert stage.execute("SELECT narrative FROM reports").fetchone()[0] is None

    finally:
        stage.close()
