## Scope and structure

The implemented data pipeline is raw CSV → Python ETL script automation → prepared CSV/manifest → DuckDB staging table → MySQL database storage → Typer queries/index experiment.

The editable local installation exposes `nhtsa` through `[project.scripts]` in `pyproject.toml`, pointing to `cli:app`. Activate `.venv` to call it directly. The existing shell wrappers remain optional conveniences.

| Module | Responsibility |
| --- | --- |
| `pipeline.py` | Profile, clean, validate, handle duplicate keys, write prepared artifacts/provenance |
| `database.py` | Connections, schema creation, DuckDB SQL staging, transactional MySQL loading, queries/introspection |
| `benchmark.py` | Index experiment, timings/plans, equality checks, cleanup |
| `analysis.py` | One/two-query analysis, DuckDB timing summaries, raw/table plan output and TXT/JSON exports |
| `experiments.py` | Prepared index, join-strategy, and grouping/granularity demonstrations |
| `cli.py` | Typer commands and terminal/JSON output |
| `sql/schema.sql` | Four InnoDB tables and latest-version view |
| `sql/queries/` | Saved queries with bound values, including an equivalent city-summary window variant |

Plain functions/dictionaries keep the project small. Blank lines separate nested blocks, output, and returns. The supplied archive is the demo baseline; compatible later CSVs can be imported into the same known schema, one CLI command at a time. The code omits schema compatibility audits, concurrent-load locks, and prepared-file change detection. Existing report/version keys retain their stored values and provenance. There are no custom application classes or separate stage services. `sql/schema.sql` implements the documented schema; `report_type` is VARCHAR(40), widened from the proposed 30 because a source category has 34 characters.

## Observed archive

There are 2,295 records and 1,899 distinct report IDs. Versions range from 1 to 5; 360 reports have multiple available versions. There are 45 reporting entities. No duplicate composite keys or selected-field validation errors were found. Maximum source lengths include entity 40, city 30, report ID 11, same-incident ID 15, and report type 34 characters. All available history is retained.

Known incident months span July 2021–June 2025, with four blank months. Six source cities and three states are blank. The archive lacks `Engagement Status`, so its target column is NULL. The proposal's illustrative 2025–2026 date window is unsuitable for this archive. Three records have type `No New or Updated Incident Reports`; they remain report records with missing descriptions preserved and must not be interpreted as three additional crashes.

## Transformation policy

- Read `utf-8-sig` with `csv.DictReader`, respecting quoted commas/newlines. Source ordinals start at 1 and count data records rather than physical lines.
- Collapse whitespace while retaining punctuation. No company aliases were needed; names are not fuzzy matched. Company/location database comparison is case insensitive and accent sensitive.
- Store CSV `Narrative` in nullable `crash_report.narrative TEXT`. This metadata preserves the original wording and paragraph breaks instead of applying the categorical whitespace cleaner. Blank/missing narratives become NULL. The archive has 2,293 nonblank descriptions, with a raw maximum of 3,454 characters. No workload query uses the description to filter, join, group, order, or interpret results; it is unindexed.
- Trim and uppercase the archive's state abbreviations. Keep city-only and state-only labels. If both are unknown, use a NULL location FK. Unknown date/place labels become NULL; a relevant `Y` unknown flag takes precedence. The original source preserves exact wording.
- Preserve categorical `Unknown` and profile category frequencies without maintaining a separate category allowlist.
- Apply explicit CA city corrections observed in the archive: `San Drancisco`, `San Fancisco`, `San Frabcisco`, `Sann Francisco` → `San Francisco`; `Los Angelas` → `Los Angeles`; `Miliptas` → `Milpitas`. Ambiguous labels such as `Foster` remain unchanged. Do not mechanically change city capitalization.
- Parse the archive's `MON-YYYY` dates into the month's first day. CLI month filters use `YYYY-MM`. This is a storage convention, not an inferred incident day.
- Reject missing identities, invalid months, and nonpositive/noninteger versions before loading. Database constraints enforce field widths, recognized states, and other relational rules. Equal duplicates count as existing. Reject every member of a conflicting normalized key group and preserve rejection ordinals/reasons.

Preparation reconciles `rows_read = rows_cleaned + rows_existing + rows_rejected`. Loading records `rows_read = rows_inserted + rows_existing + rows_rejected`. The checksum skip handles repeated loading of this same archive.

## Entity and Relationships

### Relationships

| Parent Entity | Relationship | Child Entity | Cardinality | Description |
| --- | --- | --- | --- | --- |
| `reporting_entity` | `files` | `crash_report` | `1 : 0..*` | One reporting entity files zero or more crash reports. |
| `location` | `labels` | `crash_report` | `0..1 : 0..*` | Zero or one location labels zero or more crash reports. |
| `ingestion_batch` | `introduces` | `crash_report` | `1 : 0..*` | One ingestion batch introduces zero or more crash reports. |

---

### Entities

#### `reporting_entity`

| Attribute | Data Type | Key | Notes |
| --- | --- | --- | --- |
| `entity_id` | `int` | PK |  |
| `canonical_name` | `varchar` | UK |  |

#### `location`

| Attribute | Data Type | Key | Notes |
| --- | --- | --- | --- |
| `location_id` | `int` | PK |  |
| `city_name` | `varchar` |  |  |
| `state_code` | `char` |  |  |
| `location_key` | `varchar` | UK | Generated `state|city` |

#### `ingestion_batch`

| Attribute | Data Type | Key | Notes |
| --- | --- | --- | --- |
| `batch_id` | `int` | PK |  |
| `file_sha256` | `char` | UK |  |
| `file_name` | `varchar` |  |  |
| `loaded_at` | `timestamp` |  |  |
| `rows_read` | `int` |  |  |
| `rows_inserted` | `int` |  |  |
| `rows_existing` | `int` |  |  |
| `rows_rejected` | `int` |  |  |

#### `crash_report`

| Attribute | Data Type | Key | Notes |
| --- | --- | --- | --- |
| `report_id` | `varchar` | PK |  |
| `report_version` | `int` | PK |  |
| `entity_id` | `int` | FK | References `reporting_entity` |
| `location_id` | `int` | FK | Nullable; references `location` |
| `batch_id` | `int` | FK | References `ingestion_batch` |
| `source_record_number` | `int` |  |  |
| `incident_month` | `date` |  | Nullable month convention |
| `injury_severity` | `varchar` |  |  |
| `same_incident_id` | `varchar` |  | Not unique |
| `narrative` | `text` |  | Optional incident-description metadata |

The diagram shows key attributes; SQL contains the complete definitions. MySQL generates lookup IDs, which the loader resolves through database equality. The unique generated `state|city` key handles nullable geography without duplicating state-only locations. The separator is disallowed inside city labels. No location is invented if both parts are missing.

InnoDB enforces PKs, unique keys, FKs, positive versions/ordinals, recognized states, nonempty labels, month alignment, checksum syntax, and batch reconciliation. Report identity uses binary comparison. FK-supporting indexes stay present in every experiment. `init-db` creates missing tables, adds the nullable narrative column to an older `crash_report` table if needed, and refreshes the latest-version view. It never drops a database.

## Staging and loading

Staging reads the prepared CSV and profile directly. DuckDB imports explicit types and derives distinct entities, locations, and reports with SQL. The optional on-disk stage is disposable and never receives application writes.

For a source checksum not yet loaded, the loader begins one MySQL transaction and inserts one source-file batch. It inserts/reuses lookup rows, fetches prepared report chunks from DuckDB with `fetchmany(chunk_size)`, skips existing report/version keys, inserts new versions, and updates the ledger counters together. The default chunk size is 500, configurable through `load` or the one-step `ingest` command. A database error rolls back the whole import, including earlier chunks. Provenance identifies the batch/source ordinal that first introduced each stored version. A successful checksum is skipped on repeat load.

The project uses a dedicated local database and assumes compatible CSV headers/date formats and the supplied table definitions. A later file can add a batch, skip overlapping keys, and introduce new report versions. It does not overwrite stored business values. The narrative addition has a focused additive schema upgrade and a helper to fill missing descriptions from the exact original source batch. No general migration framework is introduced. The original source checksum/filename remains available for provenance, and cleaning-rule changes can be demonstrated with a fresh dedicated database. See `docs/ingestion.md` for file/chunk semantics, counters, and examples.

## Workload

| Query | Application question | Database operations |
| --- | --- | --- |
| `entity-month` | How many latest reports does each entity have by incident month? | View, entity join, selection, grouping, ordering |
| `city-summary` | How do latest counts vary by city, roadway, and severity? | Entity/location joins, filters, aggregation, ordering |
| `city-summary-window` | The same city-summary question using ranked versions | ROW_NUMBER, materialized CTE, joins, aggregation, ordering |
| `revisions` | Which reports have multiple versions and changed severity? | MIN/MAX, HAVING, self-joins, NULL-aware comparison |
| `severity-history` | Which versions have a severity during a month range? | Equality/range predicates, stable ordering |
| `provenance` | Which batch/record introduced a report version? | Composite-key lookup, company/batch joins |

The latest view selects MAX(version) over all history before filters. `city-summary` retains unknown geography unless a geographic predicate intentionally excludes it. `severity-history` counts versions for audit. Values use bound PyMySQL parameters; query names and introspection tables are allowlisted. Month bounds are inclusive start/exclusive end.

`analyze` measures one or two saved queries on the same MySQL connection and collects estimated and/or actual plans. DuckDB aggregates normal SELECT timings; every MySQL plan is retained as returned and also rendered as a readable table. Full TXT/JSON evidence is written to `data/analysis/`. The MAX-version and ROW_NUMBER city-summary pair provides equivalent results with different query-processing strategies. See `docs/query_analysis.md`.

`showcase index|joins|grouping|all` packages the rubric's three physical-analysis topics. Index access uses the controlled before/after experiment; joins compare explicit/implicit syntax and ignored join indexes; grouping compares detail, global aggregates, and entity/month groups over the same stored versions. The shared report builder captures observed strategy counts, per-iterator rows/loops/times, and grouping reconciliation. These additional saved queries live alongside the original workload in `sql/queries/`. See `docs/physical_analysis.md`.

## Evidence and limits

The initial archive load inserted 2,295 versions with zero rejections and one batch; repeat loading preserved counts. Saved schema/results, a geographic join plan, and benchmark evidence are in `docs/evidence/`. MySQL size fields are approximate allocated data/index bytes, not exact payload or CSV sizes.

This small dataset supports local warm-cache comparisons. Counts are reports, not unique incidents or exposure-adjusted safety rates. The project has no scheduler, distributed loader, ORM, automatic migration, web frontend, or NoSQL service. The final report and shareable Drive submission remain separate student deliverables.

Implementation references: [DuckDB Python](https://duckdb.org/docs/stable/clients/python/overview), [PyMySQL](https://pymysql.readthedocs.io/en/latest/user/examples.html), [Typer commands](https://typer.tiangolo.com/tutorial/commands/), [MySQL EXPLAIN](https://dev.mysql.com/doc/refman/8.4/en/explain.html).
