"""Collect MySQL plans and use DuckDB to summarize one or two query timing runs."""

import re
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path

import duckdb
from rich.console import Console
from rich.table import Table
from rich.text import Text

from benchmark import measure_query
from database import QUERY_QUESTIONS, ROOT, query_parameters
from pipeline import write_json


def plan_operators(plan):
    """Keep MySQL's iterator order and extract the numbers shown on each tree line."""
    operators = []

    for line in plan.splitlines():

        if "-> " not in line:
            continue

        text = line.split("-> ", 1)[1]
        estimated = re.search(r"\bcost=.*? rows=([\d.eE+-]+)\)", text)
        actual = re.search(
            r"actual time=([\d.eE+-]+)\.\.([\d.eE+-]+) rows=([\d.eE+-]+) loops=(\d+)",
            text,
        )
        operation = re.split(r"\s+\((?:cost=|actual time=|never executed)", text)[0]
        depth = (len(line) - len(line.lstrip())) // 4
        actual_rows = float(actual[3]) if actual else None
        loops = int(actual[4]) if actual else None
        operators.append(
            {
                "operation": "  " * depth + operation,
                "depth": depth,
                "estimated_rows": float(estimated[1]) if estimated else None,
                "actual_rows_per_loop": actual_rows,
                "loops": loops,
                "rows_all_loops_approx": actual_rows * loops if actual else None,
                "first_row_ms": float(actual[1]) if actual else None,
                "last_row_ms": float(actual[2]) if actual else None,
            }
        )

    return operators


def raw_explain(rows):
    """Represent the unmodified EXPLAIN fields as MySQL-style batch output."""
    lines = ["\t".join(rows[0])]

    for row in rows:
        lines.append("\t".join("NULL" if value is None else str(value) for value in row.values()))

    return "\n".join(lines)


def analyze_queries(connection, names, filters, repeats=10, plan="both"):
    if plan not in {"explain", "analyze", "both"}:
        raise ValueError("--plan must be explain, analyze, or both")

    if not names or any(name not in QUERY_QUESTIONS for name in names):
        raise ValueError("Choose saved workload query names")

    queries = []

    with connection.cursor() as cursor:
        cursor.execute("SELECT VERSION() AS server_version, DATABASE() AS database_name")
        context = cursor.fetchone()

        for name in names:
            params = query_parameters(name, **filters)
            sql = (ROOT / "sql/queries" / f"{name}.sql").read_text()
            measurements, rows = measure_query(connection, sql, params, repeats, plan)
            queries.append(
                {
                    "name": name,
                    "question": QUERY_QUESTIONS[name],
                    "sql": sql,
                    "bound_sql": cursor.mogrify(sql, params),
                    "parameters": params,
                    **measurements,
                    "operators": plan_operators(measurements["explain_analyze"]),
                    "results": rows,
                }
            )

    return build_report(context, queries, plan)


def build_report(context, queries, plan="both"):
    """Use the same DuckDB summaries for comparisons and the three showcase topics."""
    timings = []
    strategies = []

    for position, query in enumerate(queries, 1):

        for duration in query["durations_seconds"]:
            timings.append((position, query["name"], duration * 1000, query["returned_rows"]))

        operations = [row["operation"].lower() for row in query["operators"]]
        strategies.append(
            {
                "query": query["name"],
                "nested loops": sum("nested loop" in text for text in operations),
                "hash joins": sum("hash join" in text for text in operations),
                "aggregates": sum("aggregate" in text for text in operations),
                "table scans": sum("table scan" in text for text in operations),
                "index ops": sum("index" in text for text in operations),
            }
        )

    with duckdb.connect() as stage:
        stage.execute(
            "CREATE TABLE timings(query_order INTEGER, query_name VARCHAR, "
            "duration_ms DOUBLE, result_rows INTEGER)"
        )
        stage.executemany("INSERT INTO timings VALUES (?, ?, ?, ?)", timings)
        summary = stage.execute(
            "SELECT query_name AS query, COUNT(*) AS runs, MAX(result_rows) AS result_rows, "
            "MIN(duration_ms) AS min_ms, MEDIAN(duration_ms) AS median_ms, MAX(duration_ms) AS max_ms "
            "FROM timings GROUP BY query_order, query_name ORDER BY query_order"
        )
        columns = [column[0] for column in summary.description]
        summary_rows = [dict(zip(columns, row)) for row in summary.fetchall()]

    report = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        **context,
        "plan_source": "MySQL",
        "summary_engine": "DuckDB",
        "plan_mode": plan,
        "timing": "One warm-up, then execute plus full fetch; plans and formatting are excluded. Queries run sequentially.",
        "summary": summary_rows,
        "queries": queries,
        "observed_strategies": strategies,
    }

    if len(queries) > 1:
        report["ordered_results_equal"] = all(
            query["results"] == queries[0]["results"] for query in queries[1:]
        )

    if len(queries) == 2:
        report["median_ratio_first_over_second"] = (
            summary_rows[0]["median_ms"] / summary_rows[1]["median_ms"]
        )

    return report


def print_table(console, title, rows):
    if not rows:

        console.print(f"{title}: no rows.")

        return

    table = Table(title=title)

    for column in rows[0]:
        table.add_column(column, overflow="fold")

    for row in rows:
        values = [
            "NULL" if value is None else f"{value:.6g}" if isinstance(value, float) else str(value)
            for value in row.values()
        ]
        table.add_row(*(Text(value) for value in values))

    console.print(table)


def display_analysis(report, console, output_format="table", limit=10):

    console.print(f"MySQL {report['server_version']} | {report['database_name']}", markup=False)

    console.print("Execute + full fetch timings (ms); summary calculated by DuckDB.")
    print_table(console, "Query performance", report["summary"])

    if "notes" in report:

        for note in report["notes"]:

            console.print(note, markup=False)

    if "granularity" in report:
        print_table(console, "Input and output granularity", report["granularity"])

    if "group_counts_reconcile" in report:

        console.print(
            f"Grouped counts reconcile with detail rows: {report['group_counts_reconcile']}"
        )

    if "index_restored" in report:

        console.print(f"Original experimental index state restored: {report['index_restored']}")

    if "ordered_results_equal" in report:

        console.print(f"Same ordered results: {report['ordered_results_equal']}")

    if "median_ratio_first_over_second" in report:

        console.print(
            f"Median ratio (first / second): {report['median_ratio_first_over_second']:.3f}x"
        )

    if output_format in {"table", "both"}:
        print_table(console, "Observed MySQL operators (counts)", report["observed_strategies"])

    for query in report["queries"]:
        console.rule(query["name"])

        console.print(query["question"], markup=False)

        console.print(query["bound_sql"], markup=False, soft_wrap=True)

        if output_format in {"raw", "both"}:

            if query["explain"]:

                console.print("Raw EXPLAIN FORMAT=TRADITIONAL (tab-separated):")

                console.print(raw_explain(query["explain"]), markup=False, soft_wrap=True)

            if query["explain_analyze"]:

                console.print("Raw EXPLAIN ANALYZE FORMAT=TREE:")

                console.print(query["explain_analyze"], markup=False, soft_wrap=True)

        if output_format in {"table", "both"}:

            if query["explain"]:
                columns = ("id", "select_type", "table", "type", "key", "rows", "filtered", "Extra")
                rows = [{column: row[column] for column in columns} for row in query["explain"]]
                print_table(console, "EXPLAIN: optimizer estimates", rows)

            if query["operators"]:
                rows = [
                    {
                        "Operation": row["operation"],
                        "Est rows": row["estimated_rows"],
                        "Rows/loop": row["actual_rows_per_loop"],
                        "Loops": row["loops"],
                        "Rows x loops ~": row["rows_all_loops_approx"],
                        "First ms": row["first_row_ms"],
                        "Last ms": row["last_row_ms"],
                    }
                    for row in query["operators"]
                ]
                print_table(console, "EXPLAIN ANALYZE: actual MySQL iterators", rows)

            print_table(
                console,
                f"Query results: first {limit} of {query['returned_rows']} rows",
                query["results"][:limit],
            )


def save_analysis(report, directory, limit=10):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    write_json(directory / "analysis.json", report)
    text = StringIO()
    display_analysis(report, Console(file=text, width=160, color_system=None), "both", limit)
    (directory / "analysis.txt").write_text(text.getvalue(), encoding="utf-8")

    for position, query in enumerate(report["queries"], 1):
        prefix = f"{position:02}-{query['name']}"

        if query["explain"]:
            (directory / f"{prefix}-explain.txt").write_text(
                raw_explain(query["explain"]) + "\n", encoding="utf-8"
            )

        else:
            (directory / f"{prefix}-explain.txt").unlink(missing_ok=True)

        if query["explain_analyze"]:
            (directory / f"{prefix}-analyze.txt").write_text(
                query["explain_analyze"], encoding="utf-8"
            )

        else:
            (directory / f"{prefix}-analyze.txt").unlink(missing_ok=True)
