from analysis import plan_operators


def test_actual_plan_numbers_and_join_hierarchy():
    plan = (
        "-> Nested loop inner join  (cost=9.5 rows=12) "
        "(actual time=0.2..0.9 rows=6 loops=1)\n"
        "    -> Index lookup on r using ix_report_location  (cost=1.5 rows=3.2) "
        "(actual time=208e-6..0.03 rows=1.5 loops=4)\n"
        "    -> Table scan on unused  (cost=1 rows=0) (never executed)\n"
    )
    rows = plan_operators(plan)

    assert len(rows) == 3
    assert rows[0]["operation"] == "Nested loop inner join"
    assert rows[0]["estimated_rows"] == 12
    assert rows[1]["operation"].startswith("  Index lookup")
    assert rows[1]["actual_rows_per_loop"] == 1.5
    assert rows[1]["loops"] == 4
    assert rows[1]["rows_all_loops_approx"] == 6
    assert rows[1]["depth"] == 1
    assert rows[1]["first_row_ms"] == 0.000208
    assert rows[2]["last_row_ms"] is None
