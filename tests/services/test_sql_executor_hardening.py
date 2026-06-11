"""
P2 (simplified): sql_executor 列数硬上限单元测试。
"""
from backend.services.sql_executor import SQLExecutor


def test_max_columns_constant():
    assert SQLExecutor.MAX_COLUMNS == 50


def test_check_columns_rejects_too_many():
    ex = SQLExecutor()
    # 51 columns
    cols = ", ".join(f"c{i}" for i in range(51))
    sql = f"SELECT {cols} FROM t"
    try:
        ex._check_columns(sql)
    except ValueError as e:
        assert "50" in str(e) or "上限" in str(e)
        return
    raise AssertionError("expected ValueError for 51 columns")


def test_check_columns_allows_normal():
    ex = SQLExecutor()
    sql = "SELECT id, name, price FROM t"
    ex._check_columns(sql)  # should not raise
