import pytest
from typer.testing import CliRunner

import cli


@pytest.mark.parametrize("dry_run", [False, True])
def test_default_cleans_outputs_and_preserves_inputs(tmp_path, monkeypatch, dry_run):
    generated = (
        "data/processed/archive/cleaned.csv",
        "data/processed/archive/rejected_rows.csv",
        "data/processed/archive/profile.json",
        "data/processed/archive/load_summary.json",
        "data/processed/archive/staging.duckdb",
        "data/processed/uploaded/profile.json",
        "data/analysis/showcase/index/query.sql",
        "data/analysis/showcase/index/analysis.json",
        "data/analysis/showcase/index/01-index-baseline-analyze.txt",
        "data/demo/revisions.json",
    )
    preserved = (
        "data/NHTSA_ADS_archive.csv",
        "data/NHTSA_ADS_112025-102026.csv",
        "data/raw/upload.csv",
        "docs/evidence/summary.json",
        "sql/schema.sql",
        "custom-output/analysis.json",
    )

    for name in (*generated, *preserved):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)

    def unexpected_connection(*args, **kwargs):
        raise AssertionError("Cleanup must not connect to MySQL")

    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "connect_mysql", unexpected_connection)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    arguments = ["default", "--dry-run"] if dry_run else ["default"]
    result = CliRunner().invoke(cli.app, arguments)

    assert result.exit_code == 0, result.output
    assert f"{len(generated)} generated files in total" in result.output

    for name in preserved:
        assert (tmp_path / name).read_text() == name

    for name in generated:
        assert (tmp_path / name).exists() == dry_run

    if not dry_run:

        for name in ("processed", "analysis", "demo"):
            assert not (tmp_path / "data" / name).exists()

        repeated = CliRunner().invoke(cli.app, ["default"])

        assert repeated.exit_code == 0, repeated.output
        assert "Removed 0 generated files" in repeated.output
