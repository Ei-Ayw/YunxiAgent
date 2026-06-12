from __future__ import annotations
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.retrieval.context import QueryContext
from backend.text2sql.domains.retail.patch import (
    is_retail_domain,
    apply_retail_overrides,
)


def test_query_context_has_domain_field():
    """QueryContext 必含 domain 字段(默认 'general')。"""
    qc = QueryContext(original_question="hello")
    assert hasattr(qc, "domain")
    assert qc.domain == "general"


def test_is_retail_domain():
    assert is_retail_domain("retail") is True
    assert is_retail_domain("general") is False
    assert is_retail_domain(None) is False


def test_apply_retail_overrides_attaches_vocab():
    """apply_retail_overrides(ctx) 注入 vocab/semantics/templates 引用。"""
    qc = QueryContext(original_question="iPhone 15 Pro 多少钱", domain="retail")
    out = apply_retail_overrides(qc)
    assert out.domain == "retail"
    # 注入 retail 域对象
    assert hasattr(out, "retail_vocab") or "retail_vocab" in out.model_dump()


def test_query_request_accepts_domain():
    """t2sql_router.QueryRequest 接受 domain 字段(默认 'general')。"""
    from backend.api.v1.t2sql_router import QueryRequest
    r = QueryRequest(question="hi")
    assert r.domain == "general"
    r2 = QueryRequest(question="hi", domain="retail")
    assert r2.domain == "retail"
