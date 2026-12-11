"""Compare the archive query before and after adding the project's experiment index."""

# load modules
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from time import perf_counter

from database import ROOT, query_parameters
from pipeline import write_json

INDEX_NAME = "ix_experiment_severity_month"
CREATE_INDEX = f"CREATE INDEX {INDEX_NAME} ON crash_report (injury_severity, incident_month)"
DROP_INDEX = f"DROP INDEX {INDEX_NAME} ON crash_report"


def index_state(connection):
    with connection.cursor() as cursor:
        cursor.execute("SHOW INDEX FROM crash_report WHERE Key_name=%s", (INDEX_NAME,))
        rows = cursor.fetchall()

    return [row["Column_name"] for row in rows] or None


def measure_query(connection, sql, params, repeats, plan="both"):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        cursor.fetchall()  # One unmeasured warm-up.
        durations = []

        for _ in range(repeats):
            start = perf_counter()
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            durations.append(perf_counter() - start)

        explain = []
        analyze = ""

        if plan in {"explain", "both"}:
            cursor.execute("EXPLAIN FORMAT=TRADITIONAL " + sql, params)
            explain = cursor.fetchall()

        if plan in {"analyze", "both"}:
            cursor.execute("EXPLAIN ANALYZE FORMAT=TREE " + sql, params)
            analyze = cursor.fetchone()["EXPLAIN"]

    result = {
        "durations_seconds": durations,
        "median_seconds": median(durations),
        "returned_rows": len(rows),
        "explain": explain,
        "explain_analyze": analyze,
        "results": rows,
    }

    return result, rows


def benchmark_index(connection, filters, output_dir, repeats=10):
    params = query_parameters("severity-history", **filters)
    sql = (ROOT / "sql/queries/severity-history.sql").read_text()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "query.sql").write_text(sql)
    write_json(output_dir / "parameters.json", params)
    original = index_state(connection)
    result = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "query": sql,
        "parameters": params,
        "repeats": repeats,
        "timing": "warm cache; execute plus full fetch; formatting and EXPLAIN excluded",
        "candidate_ddl": CREATE_INDEX,
        "initial_index_state": original,
        "success": False,
    }

    try:

        with connection.cursor() as cursor:
            cursor.execute("SELECT VERSION() AS server_version, DATABASE() AS database_name")
            result.update(cursor.fetchone())
            cursor.execute("SELECT COUNT(*) AS row_count FROM crash_report")
            result["table_rows"] = cursor.fetchone()["row_count"]

            if result["table_rows"] == 0:
                raise ValueError("Load the archive before running the benchmark")

            cursor.execute("SELECT file_sha256 FROM ingestion_batch ORDER BY batch_id")
            result["source_checksums"] = [row["file_sha256"] for row in cursor.fetchall()]
            cursor.execute("SHOW INDEX FROM crash_report")
            result["initial_indexes_and_statistics"] = cursor.fetchall()

            if original:
                cursor.execute(DROP_INDEX)

            cursor.execute("ANALYZE TABLE crash_report")
            result["baseline_statistics_refresh"] = cursor.fetchall()

        result["baseline"], before = measure_query(connection, sql, params, repeats)

        with connection.cursor() as cursor:
            start = perf_counter()
            cursor.execute(CREATE_INDEX)
            result["index_build_seconds"] = perf_counter() - start
            cursor.execute("ANALYZE TABLE crash_report")
            result["indexed_statistics_refresh"] = cursor.fetchall()

        result["indexed"], after = measure_query(connection, sql, params, repeats)
        result["results_equal"] = before == after

        if not result["results_equal"]:
            raise ValueError("The baseline and indexed query returned different results")

        result["returned_rows"] = len(after)
        result["selectivity_fraction"] = len(after) / result["table_rows"]
        result["speedup"] = (
            result["baseline"]["median_seconds"] / result["indexed"]["median_seconds"]
        )

        for condition in ("baseline", "indexed"):
            evidence = result[condition]
            write_json(output_dir / f"{condition}_explain.txt", evidence["explain"])
            (output_dir / f"{condition}_analyze.txt").write_text(evidence["explain_analyze"] + "\n")

        result["success"] = True

    except Exception as error:
        result["error"] = str(error)
        raise

    finally:
        current = index_state(connection)

        with connection.cursor() as cursor:

            if original is None and current is not None:
                cursor.execute(DROP_INDEX)

            elif original is not None and current is None:
                cursor.execute(CREATE_INDEX)

        result["final_index_state"] = index_state(connection)
        result["index_restored"] = result["final_index_state"] == original
        write_json(output_dir / "benchmark.json", result)

        if not result["index_restored"]:
            raise RuntimeError("The benchmark index was not restored")

    return result
