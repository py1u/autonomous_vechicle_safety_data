# Demo guide: NHTSA ADS workload analysis on MySQL

**Goal:** show a **working database system**, not slides. Every section below lists what to **say**, which **file** to show, which **command** to run, and which **output file** to open afterwards.

> [!NOTE]
> I don't know how long your slot is, so the timings assume about **15 minutes**. If you get **≈10 minutes**, follow the ✂️ markers to know what to skip.

---

## How the guide maps to the grading rubric (Section 11, Phase II)

| Rubric item | Where it's covered | Est. time |
| --- | --- | ---: |
| A. Data acquisition / ETL pipeline | Section 1 | 2.5 min |
| B. Schema, representative data, relationships, size | Section 2 | 2.5 min |
| C. Query workload | Section 3 | 3 min |
| D. Physical-design experiment | Section 4 | 3 min |
| E. Query processing (joins / sorting / aggregation) | Section 5 | 3 min |
| F. NoSQL | Not used (solo project): say so in one sentence during the intro | – |
| G/H. Understanding and readiness | Q&A cheat sheet at the end | – |

---

## Section 0: Pre-demo checklist (do this **before** class)

```bash
cd /Users/peter/usc/USC_DSCI551/projects
source .venv/bin/activate
mysqladmin -u root ping            # expect "mysqld is alive"; else: brew services start mysql
nhtsa query summary                # sanity check on nhtsa_demo (2,295 / 1,899)
```

- [ ] **Pick a fresh DB name** for the live load, e.g. `nhtsa_live_1124`. It must not exist yet (`init-db` never drops anything, and a previously loaded checksum is **skipped**). Check with `mysql -u root -e "SHOW DATABASES LIKE 'nhtsa_live%';"`.
- [ ] Terminal: **wide window, larger font**. The plan tables are about 160 columns wide. Run `clear` between sections.
- [ ] Open these **IDE tabs in this order** so you just click left to right:
  1. [cli.py](../cli.py)
  2. [pipeline.py](../pipeline.py)
  3. [database.py](../database.py)
  4. [schema.sql](../sql/schema.sql)
  5. [implementation.md](./implementation.md) (ER diagram, in Markdown preview)
  6. `sql/queries/`: [entity-month.sql](../sql/queries/entity-month.sql), [city-summary.sql](../sql/queries/city-summary.sql), [revisions.sql](../sql/queries/revisions.sql), [severity-history.sql](../sql/queries/severity-history.sql)
  7. [benchmark.py](../benchmark.py)
- [ ] If no project database is loaded yet, skip the initial `query summary` check above and run it after Section 1 creates and loads your fresh database.
- [ ] **Safety net:** the fixed measurement run below is saved under `docs/evidence/demo-analysis/`; earlier evidence also remains under `docs/evidence/`. Open the linked TXT reports before class. New CLI runs write to `data/analysis/`, which `nhtsa default` removes; the fixed evidence is preserved. Saved files support the live demonstration; the rubric still expects working MySQL commands.

---

## Intro (≈1 min, no commands)

**Say:**
- "Problem: NHTSA's Standing General Order crash reports for automated driving systems. Reports get **revised**, with versions 1 to 5, so the database has to keep **every version**, answer questions about the **latest** version, and trace each row back to its source file."
- "Pipeline: **Python** cleans the data → **DuckDB** stages it → **MySQL** stores it. A **Typer CLI** (`nhtsa`) wraps everything, so no SQL is typed during the demo."
- "NoSQL is out of scope for this solo project. The depth goes into physical design and plan analysis."

**Show** the CLI surface:
```bash
nhtsa --help
```
Open [cli.py L39](../cli.py#L39) (the Typer `app`) and [L224](../cli.py#L224) (the `query` command). Point out: "Each subcommand calls real ETL and database functions, and filter values are bound as SQL parameters."

---

## Section 1: Acquisition → cleaning → loading (≈2.5 min) · Rubric A

### 1a. Profile and prepare
**Code to show (30 s):**
- [pipeline.py L16](../pipeline.py#L16): `FIELD_MAP` maps 13 selected fields, including narrative metadata. The archive lacks the optional Engagement Status field.
- [pipeline.py L37](../pipeline.py#L37): explicit city typo corrections (`San Drancisco` → `San Francisco`).
- [pipeline.py L91](../pipeline.py#L91): `clean_row`: categorical whitespace collapse, `MON-YYYY` → first day of month, relevant "Unknown" flags become NULL, states uppercased. Narrative text retains its original whitespace and paragraph breaks.

**Run:**
```bash
nhtsa prepare data/NHTSA_ADS_archive.csv --out data/processed/archive
```
**Expected:** `rows_read 2295, rows_cleaned 2295, rows_existing 0, rows_rejected 0`, months `2021-07-01` → `2025-06-01`.

**Open output:** [profile.json](../data/processed/archive/profile.json). Scroll to `sha256`, `distinct_report_ids: 1899`, `missing_selected` (4 unknown months, 6 cities, 3 states), and `settings.city_aliases`. Mention that [rejected_rows.csv](../data/processed/archive/rejected_rows.csv) exists but holds only its header, because no row was rejected.

### 1b. Fresh initial load into a **new** database (shows the chunked transaction)
```bash
export MYSQL_DATABASE=nhtsa_live_1124      # your fresh name from the checklist
nhtsa init-db
nhtsa load data/processed/archive --staging data/processed/archive/staging.duckdb
```
**Expected:** `Chunk 1..5` progress lines (500, 500, 500, 500, 295), then `rows_inserted: 2295`.

**Code to show while it runs:** [database.py L114](../database.py#L114) (DuckDB derives distinct entities and locations with SQL) and [L149](../database.py#L149) (one MySQL transaction: batch row, then lookups, then chunked `executemany`, then **rollback of the whole file on any database-loading error**). Point specifically to [fetchmany at L224](../database.py#L224), [executemany at L260](../database.py#L260), and [commit/rollback at L306](../database.py#L306).

### 1c. Idempotency: repeat the load
```bash
nhtsa load data/processed/archive
```
**Expected:** `"skipped": true, "reason": "source checksum already loaded"`. **Say:** "The SHA-256 checksum is a UNIQUE key on `ingestion_batch`, so loading the same file twice never duplicates data." Show [database.py L155](../database.py#L155). Open the first load's summary before repeating if you want to show its chunk array; this repeat replaces that file with a skipped-load summary.

**Open output:** [load_summary.json](../data/processed/archive/load_summary.json)

> [!TIP]
> Keep `MYSQL_DATABASE` exported for the rest of the demo. The new database is fully loaded, so every command below works against it. If you already have a separate loaded `nhtsa_demo`, `unset MYSQL_DATABASE` returns to that configured default. Otherwise, finish the fresh schema/load before running queries; unsetting the variable does not create a database.

✂️ *10-min version:* skip 1a's code walk-through. Just run `prepare`, and only show the chunk lines plus the skipped repeat.

---

## Section 2: Schema, relationships, data, size (≈2.5 min) · Rubric B

**Show:** the ER diagram in [implementation.md L42-89](./implementation.md#L42-L89), then [schema.sql](../sql/schema.sql):
- [L63](../sql/schema.sql#L63) `crash_report`: composite PK `(report_id, report_version)` keeps history. It has 3 FKs, each with a supporting index, plus CHECK constraints (positive version, month aligned to day 1).
- [L17](../sql/schema.sql#L17) `location`: a generated `state|city` key, made UNIQUE, so nullable geography never duplicates.
- [L100](../sql/schema.sql#L100): the `latest_crash_report` view selects `MAX(report_version)` per report.

**Run:**
```bash
nhtsa query summary
nhtsa query history
nhtsa query schema --table crash_report
```
**Expected `summary`:** 45 entities, 108 locations, 1 batch, **2,295 versions, 1,899 latest reports**. Read the current `approximate_data_bytes` and `approximate_index_bytes` instead of quoting a fixed size; these are metadata estimates and can lag a fresh load. **Say:** "This is the full archive snapshot. The database size includes stored records and indexes; the row counts are exact and the byte counters are approximate."

`history` shows the ingestion ledger row (file name, checksum, counters that satisfy `rows_read = inserted + existing + rejected`, enforced by a CHECK).

**Representative joined rows:**
```bash
nhtsa query provenance --report-id 30270-10337
```
**Say:** "This one report has 2 versions. Each row joins `crash_report` → `ingestion_batch` → `reporting_entity` and shows the exact source file, checksum and CSV record number."

---

## Section 3: Query workload (≈3 min) · Rubric C

**Pattern for each query:** state the question → show the `.sql` file → run → name 1 or 2 operations it uses.

```bash
# Q1: How many latest reports does each company have by incident month (H1 2025)?
nhtsa query entity-month --from-month 2025-01 --to-month 2025-07 --limit 8
```
SQL: [entity-month.sql](../sql/queries/entity-month.sql). It reads the view, joins to the entity table, filters on a range (`--to-month` is **exclusive**), then does GROUP BY and ORDER BY.

```bash
# Q2: How do latest CA report counts vary by city, roadway and severity?
nhtsa query city-summary --state CA --limit 8
```
SQL: [city-summary.sql](../sql/queries/city-summary.sql). This is a 3-way join including a LEFT JOIN, with a 4-column GROUP BY. **Expected:** 87 groups covering 1,187 latest reports.

```bash
# Q3: Which reports were revised, and did the reported severity change?
nhtsa query revisions --limit 5 --out data/demo/revisions.json
```
SQL: [revisions.sql](../sql/queries/revisions.sql). A derived table with `HAVING COUNT(*) > 1`, a **self-join** to the first and latest versions, and a NULL-safe `<=>` comparison. **Expected:** 360 multi-version reports, 38 with changed severity (e.g. `30270-10337`: *No Injuries Reported* → *Minor*).

**Open JSON output:** `data/demo/revisions.json` shows that `--out` saves **all** rows plus the bound parameters, while the terminal shows only `--limit` rows.

> [!IMPORTANT]
> Say this once: "These are **report counts** and alleged severities, not crash rates. The dataset has no exposure denominator, so I make no safety claims."

✂️ *10-min version:* run Q2 and Q3 only.

---

## Section 4: Physical-design experiment, index before vs. after (≈3 min) · Rubric D

**Measurement reference for Sections 4–5:** captured **November 24, 2026, 22:44 UTC** against an isolated temporary MySQL database containing only the archive: **2,295 stored versions / 1,899 report IDs**. The temporary database was removed after capture. The links below open the fixed TXT/JSON evidence under `docs/evidence/demo-analysis/`, with source checksum and database context in [capture.json](./evidence/demo-analysis/capture.json). This copy survives `nhtsa default`.

Every timing table reports **median client execute + full-fetch milliseconds from 10 measured runs after one warm-up**. Queries run sequentially. Plan collection, DuckDB summaries, terminal formatting, and index construction are outside those query timings. Live commands use your currently selected `MYSQL_DATABASE` and write fresh reports to `data/analysis/`. Their subdirectory and file names match the fixed copy below. Re-running replaces those live reports, so use their current table when discussing a new run; the figures printed in this guide belong to the fixed capture. This is a local warm-cache comparison, not a claim about every dataset or machine.

**Question:** "Which stored report versions have *Serious* injury severity from July 2021 through June 2025?" Show [severity-history.sql](../sql/queries/severity-history.sql). The start is inclusive and the July 2025 end bound is exclusive.

**Code to show:** [benchmark.py L12-14](../benchmark.py#L12-L14) (the candidate composite index `(injury_severity, incident_month)`) and [L133-149](../benchmark.py#L133-L149) (the `finally` block that **always restores** the original index state). **Say:** "Same SQL, same data, same connection. Only one index changes. PK and FK indexes stay put. There's 1 warm-up and 10 measured runs, and index build time is excluded."

**Run:**
```bash
nhtsa showcase index --format both
```

**Measured result:**

| Condition | Actual execution | Traditional EXPLAIN | Output rows | Median ms |
| --- | --- | --- | ---: | ---: |
| Without experimental index — **slowest** | Scan 2,295 → filter to 25 → sort | `ALL`, `Using where; Using filesort` | 25 | **2.144** |
| With experimental index — **fastest** | Index range scan returning 25; no separate sort | `range`, `Using index condition` | 25 | **0.562** |

The indexed query was **3.82× faster** in this run. This is the controlled optimization example: identical SQL, parameters, data, and ordered results; the experimental index changes. Index construction took **76.442 ms**, recorded separately. Both the initial and restored experimental-index states were absent.

**Open these files in order:**

1. [index/analysis.txt](./evidence/demo-analysis/showcase/index/analysis.txt): show the timing table, bound SQL, raw plans, formatted plan tables, `Same ordered results: True`, and `Original experimental index state restored: True`.
2. [01-index-baseline-analyze.txt](./evidence/demo-analysis/showcase/index/01-index-baseline-analyze.txt) beside [02-index-indexed-analyze.txt](./evidence/demo-analysis/showcase/index/02-index-indexed-analyze.txt): these contain the actual MySQL execution trees. Point to the disappearing `Table scan`, `Filter`, and `Sort` operators and the new `Index range scan`.
3. [01-index-baseline-explain.txt](./evidence/demo-analysis/showcase/index/01-index-baseline-explain.txt) beside [02-index-indexed-explain.txt](./evidence/demo-analysis/showcase/index/02-index-indexed-explain.txt): optimizer estimates and access types before/after the index.
4. [analysis.json](./evidence/demo-analysis/showcase/index/analysis.json): inspect `ordered_results_equal`, `index_restored`, `index_build_ms`, and every query's `durations_seconds`. The live `data/analysis/showcase/index/benchmark.json` additionally records table rows, selectivity, source checksums, and index statistics when the CLI experiment runs.

**Why it improved:**

- **Selective predicate:** only 25/2,295 ≈ **1.09%** of versions qualify. A B+ tree lets MySQL seek to the matching range instead of checking every table record.
- **Composite-index column order:** severity is an equality condition, followed by a month range. `(injury_severity, incident_month)` matches that access pattern. Starting with the archive-wide month range would offer a less selective leading range; that reversed index was not benchmarked here.
- **Index-provided ordering:** InnoDB appends the PK to secondary indexes. With severity fixed, the remaining order is month, report ID, version, matching the SQL's ORDER BY. The captured indexed plan has no separate sort.
- **Not fully covering:** `entity_id` is outside the index, so matching records still require clustered-row access. There are only 25 matches here. A broad predicate could reduce this index's benefit; the experiment does not establish that indexes always beat scans.

**Say:** "The index reduced the input work and supplied the requested order. It returned the same 25 versions with a lower median. The optimization is supported by the plan change as well as the timer."

`Using filesort` indicates an explicit sort step; it does not establish whether MySQL spilled to disk. Use the current run's speedup, rather than promising a fixed multiplier.

---

## Section 5: Query processing, joins and aggregation (≈3 min) · Rubric E

### 5a. Read a real join plan (required)

**Question:** "How do latest California report counts vary by city, roadway type, and severity?" Show [city-summary.sql](../sql/queries/city-summary.sql), then run:

```bash
nhtsa analyze city-summary --state CA --format both
```

This command saves the plans and measures normal SELECT execution. The single-query capture returned **87 groups** with a **10.548 ms** client median. The separate EXPLAIN ANALYZE execution's root iterator ended at about **6.44 ms**; that is one instrumented server execution, not the 10-run client median.

**Open:** [city-summary/analysis.txt](./evidence/demo-analysis/city-summary/analysis.txt) for timings plus raw/formatted plans; [01-city-summary-analyze.txt](./evidence/demo-analysis/city-summary/01-city-summary-analyze.txt) for the raw execution tree; [01-city-summary-explain.txt](./evidence/demo-analysis/city-summary/01-city-summary-explain.txt) for estimates. Full data is in [analysis.json](./evidence/demo-analysis/city-summary/analysis.json).

**Walk the captured tree from its inputs upward:**

1. `Table scan on l` reads 108 locations → `Filter state='CA'` keeps 38. The WHERE on `l.state_code` turns the LEFT JOIN into an inner join.
2. `Index lookup on r using ix_report_location`, **loops=38**, ≈38.3 rows each → 1,457 versions. This is an index nested-loop join.
3. `Single-row index lookup on e using PRIMARY`, loops=1,457 (an eq_ref PK lookup).
4. View: `Covering index scan … PRIMARY` (2,295) → `Group aggregate: max(version)` → `Materialize` 1,899 → `<auto_key0>` lookup keeps **1,187** latest rows.
5. `Aggregate using temporary table` → 87 groups → `Sort` for the ORDER BY.

**Say:** "The plan shows where records are read, joined, reduced to latest versions, grouped, and sorted. The final 87 groups summarize 1,187 latest California reports."

For a quick terminal-only plan, `nhtsa query city-summary --state CA --analyze` remains available. It does not automatically create the TXT evidence above; use `nhtsa analyze` to save it. The CLI entry point is [cli.py L311](../cli.py#L311); plan capture and timing are in [benchmark.py L25](../benchmark.py#L25).

### 5b. Join syntax vs. join algorithm (best "class concept" moment)

**Question:** "Which reporting entity submitted each stored report version?"

```bash
nhtsa showcase joins --format both
```

| SQL to show | Observed algorithm | Output rows | Median ms | Rank in this run |
| --- | --- | ---: | ---: | --- |
| [join-explicit.sql](../sql/queries/join-explicit.sql) | Index nested loop | 2,295 | **13.272** | Slowest |
| [join-implicit.sql](../sql/queries/join-implicit.sql) | Index nested loop | 2,295 | **11.344** | Middle |
| [join-no-index.sql](../sql/queries/join-no-index.sql) | Hash join | 2,295 | **8.721** | Fastest |

All three returned **identical ordered results**, and `Nested-loop/hash-join contrast observed: True` was recorded. The implicit and explicit queries have the same physical strategy; their timing gap does not demonstrate a syntax optimization. The explicit run also had a **63.294 ms maximum**, illustrating why the report retains min/median/max and individual durations.

**Open these files:**

1. [joins/analysis.txt](./evidence/demo-analysis/showcase/joins/analysis.txt): rankings, observed operators, raw/formatted plans, and result equality.
2. [01-join-explicit-analyze.txt](./evidence/demo-analysis/showcase/joins/01-join-explicit-analyze.txt) and [02-join-implicit-analyze.txt](./evidence/demo-analysis/showcase/joins/02-join-implicit-analyze.txt): point to the same `Nested loop inner join` / indexed-lookup structure.
3. [03-join-no-index-analyze.txt](./evidence/demo-analysis/showcase/joins/03-join-no-index-analyze.txt): point to `Inner hash join` and its `Hash` build input.
4. The corresponding [explicit](./evidence/demo-analysis/showcase/joins/01-join-explicit-explain.txt), [implicit](./evidence/demo-analysis/showcase/joins/02-join-implicit-explain.txt), and [no-index](./evidence/demo-analysis/showcase/joins/03-join-no-index-explain.txt) EXPLAIN TXT files show the estimated access paths. [analysis.json](./evidence/demo-analysis/showcase/joins/analysis.json) stores every measured duration.

**Why the plans differ and why the hash variant can help here:**

- **Nested loop:** read 45 entities, then use `ix_report_entity` for each entity. The inner lookup shows approximately `rows=51 loops=45`, producing 2,295 versions through 45 indexed lookups. This is useful targeted access, but the unfiltered workload eventually retrieves every report version.
- **Hash join:** build a small hash table from 45 entities, scan 2,295 report versions, and match entity IDs. This trades repeated B+ tree lookups for scanning and hash matching. That is a plausible explanation for the lower median of this full-data plan. Both strategies still sort their final output.
- **The SQL change:** the third query uses `IGNORE INDEX` for this statement only; no indexes are dropped. The two normal JOIN syntaxes describe the same relationship and both use nested loops. MySQL chooses an algorithm from the eligible access paths using estimated cost.
- **Interpretation:** the hash variant had the best measured median here. A selective query or different relation sizes could favor indexed nested loops. This compares entire plans, not an isolated measurement of join CPU cost.

**Code:** show the JOIN/WHERE/IGNORE INDEX differences in the linked SQL, then [experiments.py L49](../experiments.py#L49) for the three-query comparison and observed-strategy check.

**Say:** "Both ordinary syntax forms used the same nested-loop strategy. Ignoring the join indexes changed the available paths; MySQL chose a hash join, which had the lowest median for this full-archive run."

✂️ *10-min version:* skip 5c and 5d.

### 5c. Aggregation and granularity (optional)

**Question:** "How does the work change when I retrieve individual versions, an overall summary, or a company/month summary?"

```bash
nhtsa showcase grouping --format both
```

| SQL to show | Captured plan | Result grain / rows | Median ms | Rank in this run |
| --- | --- | --- | ---: | --- |
| [report-detail.sql](../sql/queries/report-detail.sql) | Scan → sort | Individual versions / 2,295 | **8.342** | Slowest |
| [report-totals.sql](../sql/queries/report-totals.sql) | Scan → aggregate | Overall summary / 1 | **2.680** | Fastest |
| [report-groups.sql](../sql/queries/report-groups.sql) | Scan → sort → group aggregate | Entity/month groups / 375 | **4.387** | Middle |

**Open these files:**

1. [grouping/analysis.txt](./evidence/demo-analysis/showcase/grouping/analysis.txt): timings, the input/output granularity table, and reconciled version counts.
2. [01-report-detail-analyze.txt](./evidence/demo-analysis/showcase/grouping/01-report-detail-analyze.txt): scan 2,295 records, then sort the individual records.
3. [02-report-totals-analyze.txt](./evidence/demo-analysis/showcase/grouping/02-report-totals-analyze.txt): scan 2,295 records, then return one aggregate row.
4. [03-report-groups-analyze.txt](./evidence/demo-analysis/showcase/grouping/03-report-groups-analyze.txt): scan, sort by entity/month, then produce 375 groups.
5. The matching [detail](./evidence/demo-analysis/showcase/grouping/01-report-detail-explain.txt), [totals](./evidence/demo-analysis/showcase/grouping/02-report-totals-explain.txt), and [groups](./evidence/demo-analysis/showcase/grouping/03-report-groups-explain.txt) EXPLAIN files contain optimizer estimates. [analysis.json](./evidence/demo-analysis/showcase/grouping/analysis.json) retains full results and timings.

**Why the timings differ:**

- **Same input size:** all three process 2,295 selected versions. One aggregate output row does not mean only one input row was read.
- **Overall totals:** compute COUNT, COUNT(DISTINCT), SUM(CASE), MIN, and MAX, then transfer one row. Distinct counting requires additional bookkeeping, but the captured plan has no explicit result-ordering sort.
- **Grouped totals:** sort the input on entity/month so group members are adjacent, then compute each group's aggregates. That adds organization work and produces 375 output rows.
- **Details:** perform no aggregation, but sort 2,295 rows using four ordering columns and transfer/decode all 2,295 rows. Client execute/fetch timings include that result-retrieval work.

**Correctness:** `sum(group.report_versions) = total.report_versions = detail rows = 2,295`, with `group_counts_reconcile: true`. `Same ordered results: False` is expected because these queries produce different result shapes. Per-group distinct-ID counts are not assumed to be additive.

**Optimization claim:** the overall summary had the lowest median, but it answers a different question from detail retrieval. This is a granularity comparison; the summary cannot replace a query whose user needs individual records.

**Code:** [experiments.py L67](../experiments.py#L67) selects the three queries and reconciles their version counts. Point to GROUP BY in `report-groups.sql` and the aggregate expressions in `report-totals.sql`.

**Say:** "Aggregation adds computation but reduces output. The total query returned one row; the grouped query added sorting and returned 375 rows; the detail query sorted and transferred all 2,295 versions."

### 5d. Two equivalent formulations (optional, if time remains)

```bash
nhtsa analyze city-summary --compare city-summary-window --state CA --format both
```

Both answer the same latest-report question and returned the same **87 ordered groups**.

| Formulation | Median ms | Rank in this paired run |
| --- | ---: | --- |
| [city-summary.sql](../sql/queries/city-summary.sql): MAX-version view | **6.158** | Slower |
| [city-summary-window.sql](../sql/queries/city-summary-window.sql): ROW_NUMBER CTE | **4.549** | Faster |

The window formulation was **1.35× faster** in this pair. Use these two measurements for the ratio; the standalone city-summary capture in 5a is a separate run.

**Open:** [comparison analysis.txt](./evidence/demo-analysis/city-summary-vs-city-summary-window/analysis.txt), then [01-city-summary-analyze.txt](./evidence/demo-analysis/city-summary-vs-city-summary-window/01-city-summary-analyze.txt) beside [02-city-summary-window-analyze.txt](./evidence/demo-analysis/city-summary-vs-city-summary-window/02-city-summary-window-analyze.txt). The [first](./evidence/demo-analysis/city-summary-vs-city-summary-window/01-city-summary-explain.txt) and [second](./evidence/demo-analysis/city-summary-vs-city-summary-window/02-city-summary-window-explain.txt) EXPLAIN files hold estimates. [analysis.json](./evidence/demo-analysis/city-summary-vs-city-summary-window/analysis.json) records `ordered_results_equal: true` and all timings.

**Explain the tradeoff:** the MAX view materializes 1,899 report/version pairs using a covering PK scan and group aggregate. The window query scans/sorts 2,295 versions, computes ROW_NUMBER, and materializes its ranked CTE. In this captured plan, rank=1 is filtered before the entity PK lookup, reducing entity lookups to **1,187**, compared with **1,457** for the MAX formulation. The window plan pays an up-front ranking cost and changes downstream work; the complete plan had the lower median. This does not prove that window functions are always faster.

**Code:** show the two SQL formulations, then [analysis.py L63](../analysis.py#L63) for shared plan/timing capture and [analysis.py L96](../analysis.py#L96) for DuckDB summaries and ordered-result comparison. No schema/index change occurs in this comparison.

### 5e. Reading the execution-plan numbers

- `cost` and estimated `rows` are optimizer predictions, not elapsed milliseconds.
- `actual time=a..b` gives first-row and last-row iterator timings in milliseconds. These include child work; do not sum the tree's iterator times into a query total.
- With repeated loops, iterator times and row counts are per-loop averages. `rows=51 loops=45` means approximately 2,295 returned rows across those invocations; rounding makes this approximate.
- The 10-run client median includes execute plus full fetch. EXPLAIN ANALYZE is a separate instrumented execution, so its root time need not equal that median.
- The optimizer predicts costs using statistics and available access paths. A chosen plan need not have the lowest measured client time in every local run. Distinguish the observed plan change from a claim that one SQL keyword or algorithm is universally best.

Reference: [MySQL EXPLAIN ANALYZE](https://dev.mysql.com/doc/refman/8.4/en/explain.html), [hash joins](https://dev.mysql.com/doc/refman/8.4/en/hash-joins.html), and [index extensions](https://dev.mysql.com/doc/refman/8.4/en/index-extensions.html).

---

## Wrap-up (≈30 s)

"Data is reproducible and idempotent (checksums, one transaction per file, constraints). The workload covers filtering, multi-table joins, self-joins, GROUP BY/HAVING and windows. The index experiment shows a measured scan-to-range change with the sort removed. Plan reading shows nested-loop vs. hash joins, materialization and temp-table aggregation. All evidence is saved as TXT and JSON."

Optional last command, to show that tests exist:
```bash
.venv/bin/python -m pytest -q -m 'not mysql'
```

---

## Generated files and cleanup

The commands in this guide create or replace these files. Names below are relative to the listed output directory.

| Command | Output directory | Files |
| --- | --- | --- |
| `prepare` | `data/processed/archive/` | `cleaned.csv`, `rejected_rows.csv`, `profile.json` |
| `load` | `data/processed/archive/` | `load_summary.json`; `staging.duckdb` when `--staging` is supplied as shown |
| `query revisions --out ...` | `data/demo/` | `revisions.json` |
| `showcase index` | `data/analysis/showcase/index/` | `analysis.json`, `analysis.txt`, `01-index-baseline-explain.txt`, `01-index-baseline-analyze.txt`, `02-index-indexed-explain.txt`, `02-index-indexed-analyze.txt`; also `benchmark.json`, `parameters.json`, `query.sql`, `baseline_explain.txt`, `baseline_analyze.txt`, `indexed_explain.txt`, `indexed_analyze.txt` |
| `showcase joins` | `data/analysis/showcase/joins/` | `analysis.json`, `analysis.txt`, plus `01-join-explicit`, `02-join-implicit`, and `03-join-no-index`, each with `-explain.txt` and `-analyze.txt` |
| `showcase grouping` | `data/analysis/showcase/grouping/` | `analysis.json`, `analysis.txt`, plus `01-report-detail`, `02-report-totals`, and `03-report-groups`, each with `-explain.txt` and `-analyze.txt` |
| `analyze city-summary --state CA` | `data/analysis/city-summary/` | `analysis.json`, `analysis.txt`, `01-city-summary-explain.txt`, `01-city-summary-analyze.txt` |
| Optional `analyze city-summary --compare city-summary-window` | `data/analysis/city-summary-vs-city-summary-window/` | `analysis.json`, `analysis.txt`, plus `01-city-summary` and `02-city-summary-window`, each with `-explain.txt` and `-analyze.txt` |

Other inspection/query commands in this guide print to the terminal and create no files. Repeating `load` replaces `load_summary.json` with the skipped-load summary. Other `analyze` commands use the same file pattern under `data/analysis/QUERY[-vs-QUERY]/`. Default `ingest` outputs go under `data/processed/NAME-CHECKSUM/`. A DuckDB `.wal` file can also exist while staging is open.

After the demo, preview or remove generated outputs with:

```bash
nhtsa default --dry-run
nhtsa default
```

`default` removes the entire `data/processed/`, `data/analysis/`, and `data/demo/` directories in this checkout, including outputs from previous runs. It preserves original CSVs directly under `data/`, MySQL tables and ingestion batches, and the saved fallback evidence in `docs/evidence/`. Custom `--out` paths outside these directories are left alone. The standalone `benchmark` command defaults to `docs/evidence/benchmark/`, which is also preserved.

Run `prepare` again before loading after cleanup. Use a fresh `MYSQL_DATABASE` if you want to show new inserts: file cleanup does not remove the checksum already recorded in MySQL.

---

## Command cheat sheet (copy-paste order)

```bash
cd /Users/peter/usc/USC_DSCI551/projects && source .venv/bin/activate
nhtsa --help
nhtsa prepare data/NHTSA_ADS_archive.csv --out data/processed/archive
export MYSQL_DATABASE=nhtsa_live_1124
nhtsa init-db
nhtsa load data/processed/archive --staging data/processed/archive/staging.duckdb
nhtsa load data/processed/archive
nhtsa query summary
nhtsa query history
nhtsa query schema --table crash_report
nhtsa query provenance --report-id 30270-10337
nhtsa query entity-month --from-month 2025-01 --to-month 2025-07 --limit 8
nhtsa query city-summary --state CA --limit 8
nhtsa query revisions --limit 5 --out data/demo/revisions.json
nhtsa showcase index --format both
nhtsa analyze city-summary --state CA --format both
nhtsa showcase joins --format both
nhtsa showcase grouping --format both                                              # optional
nhtsa analyze city-summary --compare city-summary-window --state CA --format both  # optional
```

---

## Q&A cheat sheet (Rubric G)

| Likely question | Short answer |
| --- | --- |
| Why a composite PK instead of a surrogate ID? | `(report_id, report_version)` is the natural identity. It keeps every revision, and duplicates are rejected by the DB itself. |
| Why is `location_id` nullable? | 3 records have neither city nor state. I don't invent a location, so the FK is NULL, and the view/queries use LEFT JOIN. |
| Why DuckDB in the middle? | It stages typed CSV data and derives distinct entities and locations with SQL, without touching MySQL. It also computes timing min/median/max. All application queries run in MySQL. |
| What if loading fails halfway? | One transaction per file. Any error rolls back every chunk, and the batch row is never committed. |
| Why does the index help so much here? | Only 1.09% of versions match. Equality-then-range column order matches the predicate, and the index supplies the ORDER BY, removing the explicit sort. The captured baseline/indexed median ratio was 3.82. |
| Would `(incident_month, injury_severity)` work as well? | It would lead with a month range covering nearly the full archive, which offers less selective range access. It was not benchmarked here, so do not claim a measured speed difference. |
| Is the index covering? | No. `entity_id` isn't in it, so there's a clustered-index lookup for each of the 25 rows (cheap at this size). |
| Why not keep the index permanently? | It's an experiment. It costs extra write work on loads, and the benchmark restores the original state on purpose (`index_restored: true`). |
| Does `Using filesort` mean disk? | No. It identifies an explicit sort; this plan does not establish whether a disk spill occurred. |
| Why a hash join only with `IGNORE INDEX`? | The hints make the specified join indexes ineligible for that statement. MySQL selects a hash join under those conditions. The unhinted index nested loop reflects estimated cost; it need not have the lowest measured client median. |
| Which join was fastest? | The hash variant had the lowest captured median, 8.721 ms. Explicit and implicit syntax both used nested loops; their timing gap does not establish a syntax advantage. |
| Why was the overall aggregate fastest? | It processes all 2,295 versions but returns one row and has no explicit result-ordering sort in the captured plan. The detail query sorts and transfers 2,295 rows. They answer different questions. |
| Which result is a controlled optimization? | The index experiment changes the experimental index while keeping SQL, data, parameters, and ordered results equal. The join experiment compares full plans with the same results; grouping compares different result granularities. |
| Why is the data small? | 2,295 versions is the full NHTSA archive snapshot. The rubric values meaningful relationships over volume. Effects are in milliseconds but visible in the plans. |
| How do you know you got the latest version? | The view selects `MAX(report_version)` per `report_id` *before* filters. The `ROW_NUMBER()` version returns identical ordered results. |
| What about `NULL IS NULL OR …` in the SQL? | It's an optional-filter pattern. Parameters are bound as literals, so the optimizer folds it away (visible in the plan's Filter line). |
