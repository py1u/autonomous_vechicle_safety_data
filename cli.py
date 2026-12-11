"""
CLI Tool
- for executing queries to MySQL Database
- DuckDB as query wrapper between CLI and SQL queries

"""

# load modules
import json
from contextlib import contextmanager
from pathlib import Path
from shutil import rmtree
from typing import Annotated

import duckdb
import pymysql
import typer
from rich.console import Console
from rich.table import Table

from analysis import analyze_queries, display_analysis, save_analysis
from benchmark import benchmark_index
from database import (
    QUERY_QUESTIONS,
    ROOT,
    connect_mysql,
    database_summary,
    init_mysql,
    query_parameters,
    run_query,
    schema_details,
    stage_duckdb,
    load_mysql,
    ingest_csv,
)
from pipeline import prepare_csv, profile_csv, write_json
from experiments import run_showcase

app = typer.Typer(
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    help="NHTSA ADS: local CSV preparation, DuckDB staging, MySQL loading and queries.",
)
console = Console()


@contextmanager
def command_errors():
    try:
        yield

    except (ValueError, OSError, pymysql.MySQLError, duckdb.Error, RuntimeError) as error:

        console.print(f"Error: {error}", style="red", markup=False)
        raise typer.Exit(1) from None


def display(value, json_output=False, limit=30):
    if json_output or isinstance(value, dict):
        typer.echo(json.dumps(value, indent=2, ensure_ascii=False, default=str))


        return

    if not value:
        console.print("No results (0 rows).")


        return

    if any("Create " in key or key == "EXPLAIN" for key in value[0]):

        for row in value[:limit]:
            for key, text in row.items():

                console.print(f"{key}: {text}", markup=False)

    elif len(value[0]) > 6:
        for i, row in enumerate(value[:limit], 1):
            table = Table("Field", "Value", title=f"Result {i}")
            for key, text in row.items():

                table.add_row(key, str(text) if text is not None else "NULL")


            console.print(table)
    else:
        table = Table(show_lines=False)

        for key in value[0]:
            table.add_column(key, overflow="fold")

        for row in value[:limit]:
            table.add_row(*(str(v) if v is not None else "NULL" for v in row.values()))

        console.print(table)

    console.print(f"{len(value)} result rows; displaying {min(limit, len(value))}. Use --json for all rows.")


def show_load_chunk(chunk):

    console.print(
        f"Chunk {chunk['chunk']}: {chunk['rows_processed']} prepared rows "
        f"({chunk['rows_inserted']} inserted, {chunk['rows_existing']} existing; commit pending)."
    )


@app.command()
def profile(
    input: Annotated[Path, typer.Argument(exists=True, dir_okay=False)],
    out: Annotated[Path | None, typer.Option(help="Optional JSON profile file.")] = None,
):
    """Inspect the original CSV's fields, quality, categories, versions, and coverage."""

    with command_errors():
        result = profile_csv(input)

        if out:
            out.parent.mkdir(parents=True, exist_ok=True)
            write_json(out, result)

        display(result)


@app.command()
def prepare(
    input: Annotated[Path, typer.Argument(exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option(help="Directory for cleaned CSV, rejections, and manifest.")],
    acquired_at: Annotated[
        str | None,
        typer.Option(help="Known source acquisition date YYYY-MM-DD; otherwise unknown."),
    ] = None,
):
    """Clean, validate, deduplicate, and save reproducible preparation artifacts."""

    with command_errors():
        result = prepare_csv(input, out, acquired_at)

        display(
            {
                "output_directory": str(out.resolve()),
                **{
                    k: result[k]
                    for k in (
                        "rows_read",
                        "rows_cleaned",
                        "rows_existing",
                        "rows_rejected",
                        "incident_month_min",
                        "incident_month_max",
                    )
                },
            }
        )


@app.command("init-db")
def init_db():
    """Create the project's MySQL tables and latest-version view."""

    with command_errors(), connect_mysql(select_database=False) as connection:

        display(init_mysql(connection))


@app.command()
def load(
    directory: Annotated[Path, typer.Argument(exists=True, file_okay=False)],
    chunk_size: Annotated[
        int, typer.Option(min=1, help="Maximum prepared rows per insert chunk.")
    ] = 500,
    staging: Annotated[
        Path | None, typer.Option(help="Optional rebuildable DuckDB file; default is memory.")
    ] = None,
):
    """Stage prepared records using DuckDB SQL and load them into MySQL."""

    with command_errors():
        stage, metadata = stage_duckdb(directory, staging or ":memory:")

        try:

            with connect_mysql() as connection:
                result = load_mysql(
                    connection, stage, metadata, directory, chunk_size, show_load_chunk
                )

                display({key: value for key, value in result.items() if key != "chunks"})

        finally:
            stage.close()


@app.command()
def ingest(
    input: Annotated[
        Path,
        typer.Argument(
            exists=True, dir_okay=False, help="NHTSA CSV with the supported source headers."
        ),
    ],
    chunk_size: Annotated[
        int, typer.Option(min=1, help="Maximum prepared rows per insert chunk.")
    ] = 500,
    out: Annotated[
        Path | None,
        typer.Option(help="Preparation/output directory; default is data/processed/NAME-CHECKSUM."),
    ] = None,
):
    """Prepare a CSV and ingest it into the existing MySQL schema in chunks."""

    with command_errors(), connect_mysql() as connection:

        console.print(
            "Preparing the CSV and loading chunks; the file commits after all chunks succeed."
        )
        result = ingest_csv(connection, input, out, chunk_size, show_load_chunk)

        display({key: value for key, value in result.items() if key != "chunks"})


@app.command()
def query(
    # cli query params
    name: Annotated[
        str,
        typer.Argument(
            help=", ".join([*QUERY_QUESTIONS, "summary", "schema", "history"])
        ),
    ],
    from_month: Annotated[str | None, typer.Option(help="Inclusive YYYY-MM.")] = None,
    to_month: Annotated[str | None, typer.Option(help="Exclusive YYYY-MM.")] = None,
    entity: str | None = None,
    state: str | None = None,
    severity: str | None = None,
    report_id: str | None = None,
    version: int | None = None,
    table: Annotated[str | None, typer.Option(help="For query schema only.")] = None,
    explain: Annotated[bool, typer.Option(help="Show optimizer estimates.")] = False,
    analyze: Annotated[
        bool, typer.Option(help="Execute query and show actual timing/rows/loops.")
    ] = False,
    json_output: Annotated[
        bool, typer.Option("--json", help="Full machine-readable result.")
    ] = False,
    out: Annotated[
        Path | None, typer.Option(help="Save full results and parameters as JSON.")
    ] = None,
    limit: Annotated[
        int, typer.Option(min=1, help="Maximum rows displayed; query still fetches all rows.")
    ] = 30,
):
    """Run a saved query against MySQL. Summaries count latest reports; history counts versions."""

    with command_errors():

        if name not in {*QUERY_QUESTIONS, "summary", "schema", "history"}:
            raise ValueError("Unknown query; see query --help")

        params = query_parameters(
            name,
            from_month=from_month,
            to_month=to_month,
            entity=entity,
            state=state,
            severity=severity,
            report_id=report_id,
            version=version,
        )

        with connect_mysql() as connection:

            if name == "summary":
                rows = database_summary(connection)

            elif name == "schema":
                rows = schema_details(connection, table)

            elif name == "history":

                with connection.cursor() as cursor:
                    cursor.execute("SELECT * FROM ingestion_batch ORDER BY batch_id")
                    rows = cursor.fetchall()

            else:

                if not json_output:

                    console.print(QUERY_QUESTIONS[name], markup=False)

                rows = run_query(connection, name, params, explain=explain, analyze=analyze)

        if out:
            out.parent.mkdir(parents=True, exist_ok=True)
            write_json(
                out,
                {
                    "query": name,
                    "parameters": params,
                    "explain": explain,
                    "analyze": analyze,
                    "results": rows,
                },
            )

        display(rows, json_output, limit)


@app.command("analyze")
def analyze(
    name: Annotated[str, typer.Argument(help="Saved workload query name.")],
    compare: Annotated[
        str | None, typer.Option(help="Optional second saved query to compare.")
    ] = None,
    plan: Annotated[str, typer.Option(help="explain, analyze, or both.")] = "both",
    output_format: Annotated[str, typer.Option("--format", help="raw, table, or both.")] = "table",
    from_month: Annotated[str | None, typer.Option(help="Inclusive YYYY-MM.")] = None,
    to_month: Annotated[str | None, typer.Option(help="Exclusive YYYY-MM.")] = None,
    entity: str | None = None,
    state: str | None = None,
    severity: str | None = None,
    report_id: str | None = None,
    version: int | None = None,
    repeats: Annotated[
        int, typer.Option(min=1, max=100, help="Measured runs after one warm-up.")
    ] = 10,
    limit: Annotated[
        int, typer.Option(min=1, help="Result preview rows; JSON saves all rows.")
    ] = 10,
    out: Annotated[
        Path | None,
        typer.Option(help="Output directory; default is data/analysis/QUERY[-vs-QUERY]."),
    ] = None,
):
    """Measure one/two queries, inspect MySQL plans, and save raw and tabular evidence."""

    with command_errors():

        if output_format not in {"raw", "table", "both"}:
            raise ValueError("--format must be raw, table, or both")

        names = [name, compare] if compare else [name]
        filters = {
            "from_month": from_month,
            "to_month": to_month,
            "entity": entity,
            "state": state,
            "severity": severity,
            "report_id": report_id,
            "version": version,
        }

        with connect_mysql() as connection:
            report = analyze_queries(connection, names, filters, repeats, plan)

        directory = out or Path("data/analysis") / "-vs-".join(names)
        save_analysis(report, directory, limit)
        display_analysis(report, console, output_format, limit)

        console.print(f"Saved TXT and JSON evidence: {directory.resolve()}", markup=False)


@app.command()
def showcase(
    topic: Annotated[str, typer.Argument(help="index, joins, grouping, or all.")],
    from_month: Annotated[str | None, typer.Option(help="Inclusive YYYY-MM.")] = None,
    to_month: Annotated[str | None, typer.Option(help="Exclusive YYYY-MM.")] = None,
    severity: Annotated[
        str | None, typer.Option(help="Optional severity; index defaults to Serious.")
    ] = None,
    repeats: Annotated[int, typer.Option(min=1, max=100)] = 10,
    output_format: Annotated[str, typer.Option("--format", help="raw, table, or both.")] = "table",
    limit: Annotated[int, typer.Option(min=1)] = 3,
    out: Annotated[
        Path, typer.Option(help="Root directory for per-topic TXT/JSON reports.")
    ] = Path("data/analysis/showcase"),
):
    """Demonstrate index access, join algorithms, and aggregation/granularity."""

    with command_errors():

        if topic not in {"index", "joins", "grouping", "all"}:
            raise ValueError("Choose index, joins, grouping, or all")

        if output_format not in {"raw", "table", "both"}:
            raise ValueError("--format must be raw, table, or both")

        topics = ("index", "joins", "grouping") if topic == "all" else (topic,)
        filters = {"from_month": from_month, "to_month": to_month, "severity": severity}

        with connect_mysql() as connection:

            for selected in topics:
                directory = out / selected
                report = run_showcase(connection, selected, filters, directory, repeats)
                save_analysis(report, directory, limit)
                display_analysis(report, console, output_format, limit)

                console.print(f"Saved {selected} evidence: {directory.resolve()}", markup=False)


@app.command()
def benchmark(
    severity: Annotated[str, typer.Option(help="Choose a real category from profile.")],
    from_month: Annotated[str, typer.Option(help="Inclusive YYYY-MM.")],
    to_month: Annotated[str, typer.Option(help="Exclusive YYYY-MM.")],
    repeats: Annotated[int, typer.Option(min=1, max=100)] = 10,
    out: Annotated[Path, typer.Option(help="Evidence directory.")] = Path(
        "docs/evidence/benchmark"
    ),
):
    """Compare the same query before/after an index, save plans, and restore its state."""

    with command_errors(), connect_mysql() as connection:
        result = benchmark_index(
            connection,
            {"severity": severity, "from_month": from_month, "to_month": to_month},
            out,
            repeats,
        )

        display(
            {
                "evidence_directory": str(out.resolve()),
                "returned_rows": result["returned_rows"],
                "baseline_median_ms": result["baseline"]["median_seconds"] * 1000,
                "indexed_median_ms": result["indexed"]["median_seconds"] * 1000,
                "speedup": result["speedup"],
                "results_equal": result["results_equal"],
                "index_restored": result["index_restored"],
            }
        )


@app.command("default")
def default(
    dry_run: Annotated[
        bool, typer.Option(help="Preview generated output directories without removing them.")
    ] = False,
):
    """Remove data/processed, data/analysis, and data/demo outputs from this project."""

    with command_errors():
        total = 0
        action = "Would remove" if dry_run else "Removed"

        for name in ("data/processed", "data/analysis", "data/demo"):
            directory = ROOT / name

            if not directory.exists():
                continue

            count = sum(path.is_file() for path in directory.rglob("*"))

            if not dry_run:
                rmtree(directory)

            total += count

            console.print(f"{action} {name}/ ({count} files).", markup=False)

        console.print(f"{action} {total} generated files in total.")
        console.print("Original CSVs, MySQL tables, and docs/evidence are preserved.")


if __name__ == "__main__":
    app()
