from backend.training.sql_repair_miner import make_repair_pair


def test_make_repair_pair_basic():
    bad = "SELECT product_id, SUM(amount FROM orders"
    good = "SELECT product_id, SUM(amount) FROM orders"
    pair = make_repair_pair(nl="上月销售", bad_sql=bad, good_sql=good,
                            error="syntax error at or near 'FROM'")
    assert pair["task"] == "sql_repair"
    assert pair["rejected_sql"] == bad
    assert pair["preferred_sql"] == good
    assert pair["source"] == "archive"
