# Query Demo

Below are the commands used to run a demo and explainations of the under the hood database processes that the CLI abstracts.

## Commands

Activate the project's environment with `source .venv/bin/activate`, then use the installed `nhtsa` command.

```bash
# One query with both plans, formatted as tables.
nhtsa analyze city-summary --state CA --format table

# Two equivalent queries, showing raw plans and readable tables.
nhtsa analyze city-summary --compare city-summary-window --state CA --format both

# Raw estimates only.
nhtsa analyze city-summary --state CA --plan explain --format raw

# Raw actual iterator execution only.
nhtsa analyze city-summary --state CA --plan analyze --format raw

# Save a separate demo run with additional filters and a short result preview.
nhtsa analyze city-summary --compare city-summary-window --state CA \
  --entity 'Waymo LLC' --from-month 2025-01 --to-month 2025-07 \
  --repeats 10 --limit 5 --out data/analysis/waymo-demo
```

Use any saved workload query from `query --help`, including `entity-month`, `revisions`, `severity-history`, and `provenance`. The latter two retain their required severity/month and report-ID filters. `summary`, `schema`, and `history` are inspection commands rather than workload SQL for this comparison.

`--format` controls terminal plan formatting. The TXT report always includes raw and formatted versions of the selected plans. EXPLAIN raw files preserve every returned field as tab-separated values, with `NULL` for SQL NULL. ANALYZE raw files preserve the server's original text, whitespace, and numbers. JSON retains every result row and all timings; `--limit` affects the preview only. Raw plans are also available inside JSON.

## Where each operation runs

1. Python reads the saved MySQL SQL and binds filter values through PyMySQL.
2. MySQL executes the SELECT, `EXPLAIN FORMAT=TRADITIONAL`, and/or `EXPLAIN ANALYZE FORMAT=TREE`.
3. DuckDB receives the measured durations and result counts, then calculates minimum, median, and maximum milliseconds with SQL.
4. The CLI displays the results and writes `analysis.txt`, `analysis.json`, and separate raw plan TXT files under `data/analysis/`.

This gives the demo a callable Python/DuckDB/CLI wrapper around actual MySQL execution. The MySQL plan text is retained directly; the formatted iterator table extracts numbers already present in that text. No extension installation or additional server is needed.

## Examples:

Application question: how do latest NHTSA report counts in California vary by city, roadway type, and injury severity?

`city-summary` obtains latest report versions through MAX(version), grouped by report ID in the view. `city-summary-window` ranks versions with `ROW_NUMBER() OVER (PARTITION BY report_id ORDER BY report_version DESC)` and selects rank 1. Both then perform entity/location joins, filtering, aggregation, and ordering. The full archive comparison returned 87 groups in both versions and identical ordered results.

The observed original-query plan materializes 1,899 latest report/version pairs from 2,295 versions, with a covering primary-key scan and group aggregate. The window query instead scans/sorts the 2,295 versions, computes row numbers, and materializes the ranked CTE. The actual plan also shows the different join order/access paths chosen for each formulation. Use the saved tree to name the joins and indexes actually chosen in your current run.

The formatted EXPLAIN table shows access type (`ALL`, `ref`, `eq_ref`, etc.), chosen indexes, estimated rows, filtering, and Extra. The formatted ANALYZE table shows each iterator in tree order, estimated rows where available, actual rows per loop, loop count, first-row time, and last-row time. `NULL` means the server did not provide a metric for that iterator. Indentation preserves parent/child relationships.

`Rows x loops ~` estimates the total rows returned across iterator executions from MySQL's rounded per-loop values. The observed-operator summary identifies nested loops, hash joins, aggregates, scans, and index access. For the ready-made index, join, and aggregation scenarios, use `nhtsa showcase all`; see [physical analysis](physical_analysis.md).

MySQL's iterator timing is in milliseconds and includes child work. When an iterator has multiple loops, its reported times are averages per loop. Do not sum all iterator times to obtain the query total. The separate execute/fetch measurements include the client/server round trip and retrieval of every result row. [MySQL EXPLAIN documentation](https://dev.mysql.com/doc/refman/8.4/en/explain.html).

Each query has one unmeasured warm-up followed by the requested number of normal SELECT executions. Queries run sequentially on the same connection, and neither plan capture nor DuckDB summaries nor terminal rendering is timed. These are local warm-cache observations; the timing ratio alone does not establish which formulation is best for other datasets or filters.

For the equivalent pair, `Same ordered results: True` verifies that both formulations answer this question identically on the loaded data and filters. You may also compare unrelated saved queries; in that case inspect result equality and treat timings as measurements of different workloads. The existing `benchmark` command remains the controlled same-SQL before/after index experiment.

## Call from Python

```python
from analysis import analyze_queries, display_analysis, save_analysis
from database import connect_mysql
from rich.console import Console

with connect_mysql() as connection:
    report = analyze_queries(
        connection,
        ["city-summary", "city-summary-window"],
        {"state": "CA"},
        repeats=10,
        plan="both",
    )

save_analysis(report, "data/analysis/python-demo", limit=5)
display_analysis(report, Console(), output_format="both", limit=5)
```

Pass a one-element query list for a single query. The result dictionary contains the complete SQL/parameters, raw MySQL plans, parsed iterators, result rows, individual measurements, DuckDB summary, and comparison fields for a pair.
