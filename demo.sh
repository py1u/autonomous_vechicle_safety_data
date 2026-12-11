#!/bin/sh
# Choose a fresh MYSQL_DATABASE to show an initial load without resetting data.
set -eu
cd "$(dirname "$0")"
source_csv=${1:-data/NHTSA_ADS_archive.csv}
prepared_dir=${PREPARED_DIR:-data/processed/archive}
evidence_dir=${EVIDENCE_DIR:-docs/evidence}
./nhtsa.sh profile "$source_csv" --out "$evidence_dir/source_profile.json"
./nhtsa.sh prepare "$source_csv" --out "$prepared_dir"
./nhtsa.sh init-db
./nhtsa.sh load "$prepared_dir" --staging "$prepared_dir/staging.duckdb"
./nhtsa.sh query summary --out "$evidence_dir/summary.json"
./nhtsa.sh load "$prepared_dir"
./nhtsa.sh query schema --table crash_report --out "$evidence_dir/schema.json"
./nhtsa.sh query entity-month --from-month 2025-01 --to-month 2025-07 --out "$evidence_dir/entity-month.json" --limit 8
./nhtsa.sh query city-summary --state CA --out "$evidence_dir/city-summary.json" --limit 8
./nhtsa.sh query revisions --out "$evidence_dir/revisions.json" --limit 5
./nhtsa.sh query provenance --report-id 30270-10337 --out "$evidence_dir/provenance.json"
./nhtsa.sh query city-summary --state CA --analyze --out "$evidence_dir/city-summary-analyze.json"
./nhtsa.sh showcase all --format both --limit 3
