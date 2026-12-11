"""The three local physical-design and query-processing demonstrations."""

from analysis import analyze_queries, build_report, plan_operators
from benchmark import CREATE_INDEX, DROP_INDEX, benchmark_index


def run_showcase(connection, topic, filters, directory, repeats=10):
    if topic == "index":
        filters = {
            "severity": filters.get("severity") or "Serious",
            "from_month": filters.get("from_month") or "2021-07",
            "to_month": filters.get("to_month") or "2025-07",
        }
        benchmark = benchmark_index(connection, filters, directory, repeats)
        queries = []

        with connection.cursor() as cursor:
            bound_sql = cursor.mogrify(benchmark["query"], benchmark["parameters"])

        for phase in ("baseline", "indexed"):
            measurement = benchmark[phase]
            queries.append(
                {
                    "name": f"index-{phase}",
                    "question": "Retrieve versions with the selected severity and month range.",
                    "sql": benchmark["query"],
                    "bound_sql": bound_sql,
                    "parameters": benchmark["parameters"],
                    **measurement,
                    "operators": plan_operators(measurement["explain_analyze"]),
                }
            )

        context = {key: benchmark[key] for key in ("server_version", "database_name")}
        report = build_report(context, queries)
        report["index_restored"] = benchmark["index_restored"]
        report["initial_index_state"] = benchmark["initial_index_state"]
        report["final_index_state"] = benchmark["final_index_state"]
        report["index_build_ms"] = benchmark["index_build_seconds"] * 1000
        report["ddl"] = [DROP_INDEX, CREATE_INDEX]
        report["notes"] = [
            "Same SQL and parameters: baseline without the experiment index, then with it.",
            DROP_INDEX,
            CREATE_INDEX,
            "Primary, unique, and FK indexes remain present. Only the experiment index changes.",
            f"Index build time (outside query timings): {report['index_build_ms']:.3f} ms.",
        ]

    elif topic == "joins":
        report = analyze_queries(
            connection,
            ["join-explicit", "join-implicit", "join-no-index"],
            filters,
            repeats,
        )
        strategies = report["observed_strategies"]
        report["join_contrast_observed"] = (
            strategies[0]["nested loops"] > 0 and strategies[2]["hash joins"] > 0
        )
        report["notes"] = [
            "The first two queries change explicit JOIN to comma/WHERE syntax.",
            "The third keeps explicit JOIN and ignores join indexes for this statement only.",
            "Read the actual operators: SQL join syntax alone does not select the algorithm.",
            f"Nested-loop/hash-join contrast observed: {report['join_contrast_observed']}",
        ]

    elif topic == "grouping":
        report = analyze_queries(
            connection,
            ["report-detail", "report-totals", "report-groups"],
            filters,
            repeats,
        )
        details, totals, groups = report["queries"]
        input_rows = details["returned_rows"]
        grains = (
            "one stored report version",
            "all selected versions",
            "entity ID / incident month",
        )
        report["granularity"] = [
            {
                "query": query["name"],
                "grain": grain,
                "input versions": input_rows,
                "output rows": query["returned_rows"],
            }
            for query, grain in zip(report["queries"], grains)
        ]
        report["group_counts_reconcile"] = (
            sum(row["report_versions"] for row in groups["results"])
            == totals["results"][0]["report_versions"]
            == input_rows
        )
        report["notes"] = [
            "All three queries select the same stored versions with the same filters.",
            "Output changes from detail rows to one total row to entity/month groups.",
            "COUNT, COUNT(DISTINCT), SUM(CASE), MIN, and MAX expose aggregation work.",
            "Different result shapes are expected here; this is a granularity comparison.",
        ]

    else:
        raise ValueError("Choose index, joins, or grouping")

    report["topic"] = topic
    report["notes"].append(
        "Rows x loops is approximate because MySQL rounds per-loop row counts. "
        "Iterator times include child work; do not sum them into a query total."
    )

    return report
