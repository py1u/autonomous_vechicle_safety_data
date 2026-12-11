import csv

import pytest

from pipeline import FIELD_MAP


@pytest.fixture
def source_csv(tmp_path):
    """A tiny synthetic CSV writer; overrides use actual source headers."""

    def write(rows, name="input.csv"):
        path = tmp_path / name
        defaults = {source: "" for source in FIELD_MAP.values()}
        defaults.update(
            {
                "Report ID": "R-1",
                "Report Version": "1",
                "Reporting Entity": "Demo, Inc.",
                "Incident Date": "JAN-2024",
                "State": "CA ",
                "City": "San Francisco",
                "Highest Injury Severity Alleged": "Serious",
                "Automation System Engaged?": "ADS",
                "Roadway Type": "Street",
                "Report Type": "Monthly",
            }
        )
        fields = [*defaults, "Incident Date - Unknown", "City - Unknown"]

        with path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows({**defaults, **row} for row in rows)

        return path

    return write
