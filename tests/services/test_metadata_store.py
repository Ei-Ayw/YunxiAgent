"""
P2 (simplified): 纯 Python 单元测试 — 不连 PG,只验 MetaDoc + _build_text_blob。
"""
from backend.services.metadata_store import MetaDoc, MetadataStore


def test_metadata_doc_to_es_shape():
    doc = MetaDoc(
        doc_id="meta::products",
        table="products",
        columns={"name": "text", "price": "numeric"},
        sample_values={"name": ["手机", "电脑"]},
        text_blob="表 products 列 name(text) price(numeric) 示例 name: 手机,电脑",
        updated_at=1700000000.0,
    )
    body = doc.to_es_body()
    assert body["table"] == "products"
    assert "手机" in body["text_blob"]
    assert body["columns"]["price"] == "numeric"


def test_metadata_doc_to_embedding_text_returns_text_blob():
    doc = MetaDoc(
        doc_id="meta::a", table="a", text_blob="hello world",
    )
    assert doc.to_embedding_text() == "hello world"


def test_build_text_blob_contains_columns_and_samples():
    s = MetadataStore()
    out = s._build_text_blob(
        "orders",
        {"id": "integer", "amount": "numeric"},
        {"id": ["1", "2"]},
    )
    assert "orders" in out
    assert "id(integer)" in out or "id (integer)" in out
    assert "1" in out and "2" in out
