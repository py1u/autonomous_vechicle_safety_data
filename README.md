# Autonomous Vehicle Safety Data

**Peter Lu**  
DSCI 551 Foundations of Data Management · Fall 2026

## Introduction

This project uses one data source, the NHTSA Automated Driving System (ADS) crash-report archive
in `data/NHTSA_ADS_archive.csv`. It contains 2,295 report versions for 1,899 distinct report IDs.
Known incident months range from July 2021 through June 2025. Store the data under `/data` directory.

Python cleans the archive, DuckDB stages the records, and MySQL stores each available report
version and its source provenance. The `nhtsa` command-line interface supports ingestion and
queries on report counts, locations, injury severity revisions, and source records. The saved
performance experiments show how indexes, joins, sorting, and aggregation affect MySQL execution.

## Submission contents

Include the code and reproducibility materials in the [Google Drive submission folder](https://drive.google.com/drive/folders/1o2O_Qgu4NyM4WHKkNnbGoE1kSaeKpudD?usp=sharing). The report also links to the [GitHub repository](https://github.com/py1u/autonomous_vechicle_safety_data).

| Include | Files and directories |
| --- | --- |
| Python source and entry points | `cli.py`, `pipeline.py`, `database.py`, `analysis.py`, `benchmark.py`, `experiments.py`, `main.py`, `nhtsa.sh`, `demo.sh` |
| MySQL schema and saved queries | `sql/`, including `schema.sql` and `queries/` |
| Setup and tests | `pyproject.toml`, `requirements.txt`, `requirements-dev.txt`, `.env.example`, `.gitignore`, `tests/` |
| Documentation | `README.md`, `cli_demo.md`, and `docs/`, including the NHTSA data dictionary and the evidence referenced by the demo guide |
| Frozen input | `data/NHTSA_ADS_archive.csv` |
| Frozen results and figures | `data/analysis/` and `assets/` |

Copy `docs/evidence/` into the Drive package directly because Git ignores it. Omit local credentials
(`.env`), the virtual environment (`.venv/`), caches, the unused
`data/NHTSA_ADS_112025-102026.csv`, and proposal drafts. The existing `nhtsa_demo_backup.sql` is an
optional November 24 snapshot. Submit `output/pdf/final_report.pdf` separately through the course
submission channel because the cover includes the student ID.

## Review the frozen results

The input archive, saved CLI outputs, and screenshots are frozen for submission. The December 10
performance results used in the final report can be reviewed directly.

| Experiment | Saved terminal output |
| --- | --- |
| Index range scan and ordering | [Index analysis](data/analysis/showcase/index/analysis.txt) |
| Nested loops and hash join | [Join analysis](data/analysis/showcase/joins/analysis.txt) |
| Detail rows and aggregation | [Grouping analysis](data/analysis/showcase/grouping/analysis.txt) |
| California summary with MAX and ROW_NUMBER | [California query comparison](data/analysis/city-summary-vs-city-summary-window/analysis.txt) |

Each experiment directory includes its `analysis.json` and raw MySQL plan files. The earlier
captures under `docs/evidence/` support the demo guide. Use the saved artifacts for submission
review. The setup and CLI commands below document reproduction in a separate checkout with a
dedicated local MySQL database.

## Setup

Runtime dependencies are pinned in `requirements.txt`; tests add `requirements-dev.txt`.

```bash
# Create an environment only if .venv does not already exist.
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python -r requirements-dev.txt
uv pip install --python .venv/bin/python --no-deps --editable .
cp .env.example .env
```

**Optional**: Setting up MySQL and running query commands. 

Edit `.env` for your local MySQL connection. Defaults are TCP `127.0.0.1:3306`, user `root`, empty password, database `nhtsa_demo`. You must set the name of the database as mentioned. Environment variables override `.env`;

**Optional**: Recreating the virtual environment and uv. 

This directory belongs to a larger uv workspace. uv is used as the package manager and virtual environment. The explicit `uv pip install --python .venv/bin/python ...` commands target this project's existing environment and preserve unrelated notebook packages. The editable install creates the `nhtsa` command in `.venv/bin` and uses the Python files in this checkout.

## Start with the installed CLI

These CLI examples use the virtual environment created during setup.

```bash
cd <path_to_root_project_directory>
source .venv/bin/activate

nhtsa --help
nhtsa query --help
nhtsa query summary
nhtsa showcase all --format both
```

`nhtsa` is the name of the cli created for the project. The commands above provide a overview and showcase of the project data pipeline execution end-to-end. 

The command is declared in `pyproject.toml`:

```toml
[project.scripts]
nhtsa = "cli:app"
```

This connects the terminal command `nhtsa` to the Typer `app` in `cli.py`. Each `@app.command()` function adds a subcommand. Start by reading `app = typer.Typer(...)`, then the `query` and `showcase` functions to see how their arguments/options call the underlying Python functions.

The `--editable` option means Python source edits are used on the next invocation. Reinstall when changing the command's entry point or packaging configuration. This setup is for working directly in the local checkout, including its SQL files. See [Typer packaging](https://typer.tiangolo.com/tutorial/package/) and [editable installs](https://setuptools.pypa.io/en/latest/userguide/development_mode.html) for the packaging concepts.

## Run

Below is a demo of the commands to may run end to end. This is not a exhaustive list. Commands include loading the data, running preset queries, and comparing the query performance and visualizing the query execution order on the cli.  

```bash
nhtsa --help
nhtsa profile data/NHTSA_ADS_archive.csv --out docs/evidence/source_profile.json
nhtsa prepare data/NHTSA_ADS_archive.csv --out data/processed/archive
nhtsa init-db
nhtsa load data/processed/archive --staging data/processed/archive/staging.duckdb
nhtsa query summary
nhtsa load data/processed/archive  # Repeated checksum: skipped.

nhtsa query entity-month --from-month 2025-01 --to-month 2025-07
nhtsa query city-summary --state CA --entity 'Waymo LLC'
nhtsa query revisions --limit 5
nhtsa query provenance --report-id 30270-10337
nhtsa query severity-history --severity Serious --from-month 2021-07 --to-month 2025-07
nhtsa query schema --table crash_report
nhtsa query history
nhtsa query city-summary --state CA --analyze
nhtsa benchmark --severity Serious --from-month 2021-07 --to-month 2025-07 --repeats 10
```

More on CLI: 

`python cli.py ...`, `python main.py ...`, and the existing `./nhtsa.sh` wrapper also remain available. Commands are `profile`, `prepare`, `init-db`, `load`, `ingest`, `query`, `analyze`, `showcase`, `benchmark`, and `default`. `query history` shows ingestion batches. Use the filters relevant to the selected query; values are bound SQL parameters and `--to-month` is exclusive. For `query`, `--limit` controls display, `--json` returns all rows, and `--out FILE` saves results/parameters. `--explain` shows optimizer estimates; `--analyze` shows actual rows/loops/timing.

## Clear generated demo files

Use these cleanup commands in a separate reproduction checkout. Keep the submission's
`data/analysis/` directory intact.

```bash
nhtsa default --dry-run  # Preview the directories and file counts.
nhtsa default            # Remove the generated output directories.
```

`default` removes this checkout's `data/processed/`, `data/analysis/`, and `data/demo/` directories and everything inside them, including prepared CSVs, JSON/TXT reports, generated benchmark SQL, and DuckDB staging files. It works without MySQL running. Original source CSVs in `data/`, MySQL tables/ingestion history, and saved evidence in `docs/evidence/` are preserved. Custom output paths outside those three directories are left alone.

Run `prepare` again before the next `load`. Cleanup does not reset the database's source-checksum history, so a fresh initial-load demo still needs an unused `MYSQL_DATABASE`. See [the demo file inventory](docs/demo_guide.md#generated-files-and-cleanup) for the files created by each command.

## Ingest a CSV in chunks

Data loading is accomplished by moving the data in chunks instead of bulk upload to MySQL. A database schema is estabilished and created in MySQL and data is ingested with a default chunk size of 500 records. 

```bash
# Create the project schema once, then ingest a compatible NHTSA CSV.
nhtsa init-db
nhtsa ingest data/NHTSA_ADS_archive.csv --chunk-size 500
nhtsa query history

# Prepared files can also be loaded with a chosen chunk size.
nhtsa load data/processed/archive --chunk-size 100
```

`ingest` combines Python preparation, DuckDB staging, and MySQL loading. The CSV must use the supported NHTSA headers and `MON-YYYY` incident months. `--out DIRECTORY` selects the preparation/output directory; the default is `data/processed/NAME-CHECKSUM/`. The original CSV stays unchanged.

**Understanding the checksums**:

**One `ingestion_batch` row represents one CSV import.** The 2,295-row archive is sent in five chunks at size 500: 500, 500, 500, 500, and 295. All newly inserted versions share that import's `batch_id`. Chunks run inside one transaction, and a database error rolls back the whole file. CLI progress marks chunk writes as pending until the import completes.

A different CSV checksum creates another import row. Report/version keys already in MySQL count as existing and keep their stored values/provenance; new keys, including higher report versions, are inserted. Re-ingesting the same file content is skipped without another batch row. The existing archive is already loaded in `nhtsa_demo`, so this exact command will skip it there. A new compatible CSV can add another batch.

`load_summary.json` records the latest invocation's counters, chunk size, chunk count, and per-chunk details. `query history` reads the committed per-file ledger from MySQL. See [ingestion batches and chunk loading](docs/ingestion.md) for the table fields and examples.

## Three physical-analysis demonstrations

Three tests are run to demonstrate physical design and query analysis: Index usecase, internal join algorithms, and data aggregation. 

```bash
nhtsa showcase index
nhtsa showcase joins
nhtsa showcase grouping

# Run all three with raw plans and readable tables.
nhtsa showcase all --format both
```

| Topic | Comparison | Verified archive result |
| --- | --- | --- |
| `index` | Same query before/after `DROP INDEX` / `CREATE INDEX` | Scan 2,295 rows versus range-scan 25; same 25 output versions |
| `joins` | Explicit JOIN, comma/WHERE, and JOIN with join indexes ignored | Both syntax forms use nested loops; the third uses a hash join; identical 2,295 output rows |
| `grouping` | Detail, global aggregates, and entity/month GROUP BY | 2,295 detail rows → one total row or 375 groups; counts reconcile |

The operator table exposes estimated rows, actual rows per loop, loops, approximate rows across all loops, and first/last-row timings. The strategies table identifies the algorithms actually present in MySQL's plan. The grouping scenario also shows input/output cardinality and result grain. Normal SELECT timings include full fetch; plan collection, formatting, and index build time are separate.

Each topic writes TXT/JSON and raw plans under `data/analysis/showcase/TOPIC/`. Use `--format raw|table|both`, `--repeats`, `--limit`, and optional `--from-month`, `--to-month`, or `--severity`. The index topic defaults to `Serious`, July 2021 through June 2025; the other topics default to all stored versions. The experimental index's original state is restored. JOIN syntax alone does not determine the join algorithm; the showcase verifies it in the actual plan.

## Analyze or compare queries

Below are some preset queries and using the `analyze` tag argument to compare the query performance and show the query execution order. 

```bash
# One query: readable EXPLAIN and EXPLAIN ANALYZE tables plus a result preview.
nhtsa analyze city-summary --state CA

# Two equivalent queries: compare timings, joins, and latest-version strategies.
nhtsa analyze city-summary --compare city-summary-window --state CA --format both

# Raw MySQL EXPLAIN values or the original EXPLAIN ANALYZE tree.
nhtsa analyze city-summary --state CA --plan explain --format raw
nhtsa analyze city-summary --state CA --plan analyze --format raw
```

Files are saved automatically in `data/analysis/QUERY[-vs-QUERY]/`, or a directory specified with `--out`:

- `analysis.txt`: timing comparison, bound SQL, raw plans, readable plan tables, and result previews.
- `analysis.json`: complete results, parameters, every timing, raw plans, and parsed operator metrics.
- `01-QUERY-explain.txt` and `01-QUERY-analyze.txt`: raw MySQL EXPLAIN fields (tab-separated) and the unchanged ANALYZE tree. Comparison queries use the `02-` prefix.

**Using a shell exeuction to run a demo**

Shell commands can be run below to execute the data pipeline and query analysis for a user. 

`./demo.sh` runs the full rehearsal. To show a new initial load, choose an unused dedicated name:

```bash
MYSQL_DATABASE=nhtsa_rehearsal_01 ./demo.sh
```

The script uses the archive's actual dates/categories and never drops an existing database. Changing cleaning rules requires a fresh dedicated database because a successful source checksum is loaded only once.

## Data and evidence

`sql/schema.sql` defines `reporting_entity`, `location`, `ingestion_batch`, and `crash_report`. The report key is `(report_id, report_version)`. The `latest_crash_report` view selects the highest stored version for each report ID.

Preparation writes `cleaned.csv`, `rejected_rows.csv`, and `profile.json`: the source SHA-256 checksum, headers/profile, corrections, counters, and data-record ordinals.

Python functions perform cleaning; DuckDB SQL derives companies, locations, and the report projection. Another library PyMySQL resolves real database IDs, transfers records, and commits one reconciled data transaction. All application queries and benchmarks execute against MySQL. No extension download, ORM, web server, or NoSQL service is used in the project.
