# Ingestion batches and chunk loading

## What ingestion_batch represents

`ingestion_batch` is the import ledger. A row describes one successfully processed CSV file. The actual report versions are stored in `crash_report`; its `batch_id` FK identifies the import that first introduced each version.

| Field | Meaning |
| --- | --- |
| `batch_id` | MySQL-generated identifier shared by new report versions from the import |
| `file_name` | Source CSV filename |
| `file_sha256` | Unique content fingerprint; repeated bytes are skipped, including renamed copies |
| `source_url` | Known NHTSA source reference |
| `loaded_at` | Database load timestamp, using the application's UTC session |
| `rows_read` | Original CSV data-record count |
| `rows_inserted` | Newly stored report/version keys |
| `rows_existing` | Keys already stored, plus equal duplicates found during preparation |
| `rows_rejected` | Records rejected during preparation |

MySQL enforces `rows_read = rows_inserted + rows_existing + rows_rejected`. An import containing only already-known keys can still have a ledger row when its file checksum is new. The row records that the new file was processed even though it introduced no versions.

## A source-file batch and an insert chunk

A **batch** is the complete CSV import represented in the database. A **chunk** is the maximum number of prepared report rows handled in one loading step.

For a fresh database and the 2,295-row archive at `--chunk-size 500`:

| Chunk | Prepared rows | Shared batch_id |
| --- | ---: | ---: |
| 1 | 500 | 1 |
| 2 | 500 | 1 |
| 3 | 500 | 1 |
| 4 | 500 | 1 |
| 5 | 295 | 1 |

The ledger contains one row: `rows_read=2295`, `rows_inserted=2295`, `rows_existing=0`, `rows_rejected=0`. The chunk size does not change the report grain, PKs, FKs, or number of source-file ledger rows. Chunking uses the same four-table layout, including the optional narrative metadata column.

The previous loader already issued 500-row insert groups, but first fetched all prepared report rows into a Python list. The loader now calls DuckDB `fetchmany(chunk_size)` and handles each chunk before fetching the next. Python profiling/preparation still reads the source for cleaning and duplicate decisions; this is a local project rather than a fully streaming ingestion service.

## Run from the CLI

```bash
source .venv/bin/activate
nhtsa init-db

# Prepare, validate, stage, and ingest one CSV.
nhtsa ingest data/NHTSA_ADS_archive.csv --chunk-size 500

# Use an explicit preparation directory if preferred.
nhtsa ingest path/to/uploaded.csv --chunk-size 100 --out data/processed/uploaded

# Inspect the per-file ledger and report provenance.
nhtsa query history
nhtsa query provenance --report-id 30270-11087
```

`ingest` accepts a local file path. It runs the same Python transformation rules as `prepare`, stages explicit types in DuckDB, resolves the real MySQL entity/location IDs, and inserts the reports in chunks. It assumes the existing project schema and supported source headers/month format. The default output directory includes the source stem and a checksum prefix, so different file contents have separate preparation artifacts.

The separate workflow is also available:

```bash
nhtsa prepare path/to/uploaded.csv --out data/processed/uploaded
nhtsa load data/processed/uploaded --chunk-size 100
```

Progress reports each chunk's processed/new/existing counts. Writes are pending until the complete file commits. A database error in a later chunk rolls back earlier chunks, lookup inserts, and the new ledger row together. Preprocessing rejections remain in `rejected_rows.csv`; valid records can still be loaded and the rejection count is recorded.

## Later CSVs and overlapping records

The file checksum and report/version key solve different problems:

- The same file content is skipped and creates no additional ledger row or insert chunks.
- A different CSV creates a new ledger row. Each chunk checks its `(report_id, report_version)` keys against MySQL and skips keys already stored.
- A higher version is a new key and is inserted. The latest-version view automatically selects the highest available version.
- An existing key retains its first stored values and original `batch_id`/source ordinal. Updating business values requires a new report version; this loader does not overwrite an existing version.

For example, if a second CSV has 100 valid rows containing 80 existing keys and 20 new keys, its ledger row records 100 read, 20 inserted, 80 existing, and zero rejected. The 20 new versions link to the second batch; the original 80 keep their first batch's provenance.

`load_summary.json` describes the latest invocation. It contains `chunk_size`, `chunks_processed`, and `chunks` with row counts and first/last source ordinals. Those ordinals count CSV data records, including ones rejected before loading; they are not physical text-line numbers. Chunk details refer to the distinct prepared records, so preprocessing rejections and equal duplicates can make chunk totals smaller than the raw CSV count.

On an exact-file repeat, the invocation summary reports zero inserts and zero chunks. The committed ledger keeps the counters from the original successful import; inspect it with `query history`.

## Call from Python

```python
from database import connect_mysql, ingest_csv

with connect_mysql() as connection:
    summary = ingest_csv(
        connection,
        "path/to/uploaded.csv",
        output_dir="data/processed/uploaded",
        chunk_size=500,
    )

print(summary["batch_id"], summary["chunks_processed"])
```

The schema remains four persistent tables. There is no separate chunk table or job scheduler. This keeps the feature focused on populating MySQL and recording source provenance for the existing query workloads.

## Narrative metadata and existing databases

The CSV's optional `Narrative` column maps to `crash_report.narrative TEXT NULL`. The original nonblank text is preserved, including punctuation, internal/outer whitespace, and paragraph breaks. Missing or whitespace-only text becomes NULL. The latest-version view exposes this column, but the saved workloads and performance analysis exclude it. There is no narrative index or text interpretation step.

New imports carry the text through preparation, DuckDB staging, and chunked MySQL insertion. Regenerate prepared CSVs after this schema change so they contain the new field. `nhtsa init-db` creates the column for a new database or adds it to an existing table, then refreshes the view.

The existing `nhtsa_demo` database has already been upgraded and populated from the unchanged archive: 2,293 stored descriptions and two NULL values. Report/version keys, batch/source-record provenance, ledger counters, and index definitions were preserved. All 12 saved workload result sets were checked before/after and matched.

Normal repeat ingestion still skips an already loaded checksum. To apply this metadata backfill to another database populated with the older schema, run `nhtsa init-db`, then use the original source file:

```python
from database import backfill_narratives, connect_mysql, stage_duckdb
from pipeline import prepare_csv

directory = "data/processed/archive"
prepare_csv("data/NHTSA_ADS_archive.csv", directory)
stage, metadata = stage_duckdb(directory)

try:
    with connect_mysql() as connection:
        print(backfill_narratives(connection, stage, metadata))
finally:
    stage.close()
```

The helper fills only NULL narratives. It requires the source checksum to match an existing batch and matches each report/version, first-source batch ID, and source-record ordinal. It preserves existing description values and creates no new batch row. Repeating the backfill updates zero rows once all available text is present.
