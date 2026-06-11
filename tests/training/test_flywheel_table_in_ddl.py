def test_flywheel_table_in_ddl():
    src = open("/Users/apple/yunxiAgent/backend/services/memory/database.py", encoding="utf-8").read()
    assert "flywheel_samples" in src
    assert "uq_flywheel_trace" in src
