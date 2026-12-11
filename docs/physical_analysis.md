# Physical design and query-processing 


This guide explains how to run query processing and analysis. From the project directory, activate the environment with `source .venv/bin/activate`. The installed `nhtsa` command invokes the Typer application directly.

```bash
nhtsa showcase index --format both
nhtsa showcase joins --format both
nhtsa showcase grouping --format both

# The same three topics in one call.
nhtsa showcase all --format table --limit 3
```

All queries and EXPLAIN statements execute in MySQL. DuckDB summarizes the client execute/fetch measurements. Each topic writes `analysis.txt`, `analysis.json`, and separate raw EXPLAIN/EXPLAIN ANALYZE TXT files under `data/analysis/showcase/TOPIC/`. Index evidence also includes `benchmark.json`, the candidate DDL, SQL, parameters, and index-state checks.

Default measurements use one warm-up and ten measured executions on the same connection. `--repeats` changes this count. `--format raw|table|both` selects terminal formatting, and `--limit` controls the result preview. JSON preserves all result rows and raw timing runs. Optional month/severity filters are applied to every query in a topic. For `index`, defaults are `Serious`, inclusive `2021-07`, exclusive `2025-07`; joins and grouping default to the complete archive.

These scenarios intentionally inspect **stored report versions**. The archive has 2,295 versions of 1,899 reports. These counts describe database records rather than unique real-world incidents.

## 1. Index-based access

Application question: which stored report versions have a reported Serious injury severity in the archive's incident-month range?

The two conditions use the exact same SQL from `sql/queries/severity-history.sql`, the same parameters, and unchanged data:

```sql
SELECT report_id, report_version, entity_id, incident_month, injury_severity
FROM crash_report
WHERE injury_severity = 'Serious'
  AND incident_month >= '2021-07-01'
  AND incident_month < '2025-07-01'
ORDER BY incident_month, report_id, report_version;
```

The program changes only the reserved experimental index:

```sql
DROP INDEX ix_experiment_severity_month ON crash_report;
CREATE INDEX ix_experiment_severity_month
    ON crash_report (injury_severity, incident_month);
```

The baseline is the state without this index. If it was initially absent, the first DROP is unnecessary. The indexed condition creates it, then cleanup restores and verifies the original state. Table data and the PK/unique/FK-supporting indexes remain present. Dropping the table would remove the data and would not isolate the effect of this index.

Observed on the full local archive:

- Baseline: `Table scan on crash_report`, 2,295 rows read, filter to 25, explicit sort. Traditional EXPLAIN reports `ALL` and `Using filesort`.
- Indexed: `Index range scan` on the severity/month index, 25 matching rows, one loop, no separate sort iterator. Traditional EXPLAIN reports `range` and `Using index condition`.
- Both return the same ordered 25 versions. Severity equality and month range match the index's column order; the InnoDB secondary-index primary-key suffix supports the stable ordering in the observed plan.
- In the refreshed 10-run showcase, client medians were approximately **1.294 ms** without the index and **0.252 ms** with it. Every duration is saved. Index creation time is recorded separately and excluded from query timings.

Discussion: explain selectivity (25/2,295), B-tree range access, why severity comes first, scans versus lookups, and whether a sort remains. The SELECT retrieves `entity_id`, which is outside the candidate index, so this is not described as a fully covering SELECT. `Using filesort` indicates an explicit sort, without proving a disk spill.

## 2. JOIN syntax and actual join algorithms

Application question: retrieve each stored report version with the name of its reporting entity.

The scenario runs three saved queries with identical projections, filters, and stable ordering:

| Query | SQL change | Observed physical join |
| --- | --- | --- |
| `join-explicit` | `FROM crash_report r JOIN reporting_entity e ON e.entity_id = r.entity_id` | Nested loop |
| `join-implicit` | `FROM crash_report r, reporting_entity e WHERE e.entity_id = r.entity_id` | Nested loop |
| `join-no-index` | Explicit JOIN with `IGNORE INDEX` on the join lookup indexes | Hash join |

The third query applies index hints only to that SELECT:

```sql
FROM crash_report r IGNORE INDEX (ix_report_entity)
JOIN reporting_entity e IGNORE INDEX (PRIMARY, uq_entity_name)
    ON e.entity_id = r.entity_id
```

No indexes are removed for this topic. MySQL chooses the physical algorithm based on the available access paths and cost estimates. Replacing explicit JOIN syntax with comma/WHERE syntax does not by itself require nested loops or a hash join. The CLI counts actual `Nested loop` and `Hash join` iterators and reports whether the expected contrast was observed. [MySQL hash join documentation](https://dev.mysql.com/doc/refman/8.4/en/hash-joins.html).

Observed on this archive:

- Both ordinary syntax forms scan 45 entity entries through the covering company-name index, then use the report entity index in a nested loop. The inner lookup averages 51 rows for 45 loops, producing 2,295 joined versions.
- With those join indexes ignored, the hash plan scans/builds a hash from 45 entity rows and scans/probes 2,295 report rows. EXPLAIN ANALYZE explicitly identifies `Inner hash join` and the `Hash` child.
- All three return identical ordered rows. Client medians in the refreshed 10-run showcase were approximately **11.518 ms**, **11.052 ms**, and **8.121 ms** respectively.

Discussion: distinguish SQL syntax from the physical algorithm, explain the outer input and repeated inner lookup, then compare hash-build/probe work. The two syntax forms chose the same physical strategy; their timing gap is not evidence of a different join algorithm. The hash comparison changes index eligibility, so its total runtime reflects the complete resulting plan, including scans and sorting. It does not establish that hash joins are universally faster.

An explicit INNER JOIN can be nested-loop or hash based. An outer join also describes result semantics rather than a promise of a particular physical algorithm. Use the operators observed in your own report instead of inferring an algorithm from the keyword.

## 3. Aggregation, grouping, and data granularity

Application question: inspect the selected stored report versions, summarize their totals, then summarize them by reporting entity and incident month.

The same source table and WHERE predicates feed all three queries:

| Query | Functions / operation | Result grain | Full-archive rows |
| --- | --- | --- | ---: |
| `report-detail` | SELECT individual versions | One report/version | 2,295 |
| `report-totals` | COUNT, COUNT(DISTINCT), SUM(CASE), MIN, MAX | All selected versions | 1 |
| `report-groups` | COUNT, COUNT(DISTINCT), SUM(CASE), GROUP BY | Entity ID / incident month | 375 |

`SUM(CASE WHEN injury_severity IN ('Serious','Fatality') THEN 1 ELSE 0 END)` counts versions in those reported categories. MIN/MAX show the selected known month range. COUNT(*) measures stored versions; COUNT(DISTINCT report_id) measures report IDs. Distinct report IDs remain distinct from unique incidents.

The global aggregate's actual plan consumes a 2,295-row scan and produces one row. The grouped plan sorts by entity/month and applies a group aggregate, producing 375 rows. The CLI shows these iterator inputs/outputs and verifies:

```text
sum(group.report_versions) = total.report_versions = number_of_detail_rows
2295 = 2295 = 2295
```

Different result shapes are expected in this topic. `Same ordered results: False` reflects the change in granularity. The separate `group_counts_reconcile: true` verifies the additive version counts. Per-group distinct-ID counts are not assumed to be additive across groups.

Client medians in the refreshed 10-run showcase were approximately **6.618 ms** for detail, **2.238 ms** for the global aggregate, and **3.993 ms** for groups. The detail query also fetches far more rows. Use the server iterator timings to discuss scan/sort/aggregate work and the client measurements to discuss end-to-end execute/fetch cost. A smaller result can reduce retrieval cost even when aggregation adds server work.

MySQL can use different physical strategies for GROUP BY depending on indexes, selected functions, and predicates. This archive's captured plan shows sorting/group aggregation; avoid naming a temporary-table, index grouping, or external-sort strategy unless it appears in the actual plan. [MySQL GROUP BY optimization](https://dev.mysql.com/doc/refman/8.4/en/group-by-optimization.html).

## Reading the execution tables

The summary reports client minimum/median/maximum milliseconds. The observed-strategy table counts the nested-loop, hash-join, aggregate, table-scan, and index-access iterators actually present.

For each iterator, the table and JSON retain:

- Estimated rows from the optimizer when available.
- Actual returned rows per loop and the loop count.
- `Rows x loops ~`: approximate total returned rows across all executions of that iterator, derived from rounded per-loop values.
- Time to the first row and time through the last row, in milliseconds.
- Tree indentation/depth for parent/child relationships.

MySQL's iterator timings include child work and are averages per loop when the iterator loops more than once. They are not exclusive per-operator CPU times; do not add the iterator times together as a query total. Some nodes do not supply every metric, shown as NULL. These are warm-cache local observations, and repeating the commands will produce different timings. [MySQL EXPLAIN ANALYZE](https://dev.mysql.com/doc/refman/8.4/en/explain.html).

`analyze QUERY --compare QUERY` remains available for custom saved-query pairs; `showcase` provides the prepared three-topic sequence for the course demo. The Python entry point is `experiments.run_showcase(connection, topic, filters, output_directory, repeats=10)`; use `analysis.save_analysis` and `analysis.display_analysis` to save/display its report.
