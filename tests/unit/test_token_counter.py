import pytest
from backend.core.token_counter import count_tokens, truncate_to_tokens

def test_count_tokens():
    text = "Hello, world!"
    # 简单的分词估算或 tiktoken
    count = count_tokens(text)
    assert count > 0
    assert isinstance(count, int)

def test_truncate_to_tokens():
    text = "This is a long sentence that should be truncated."
    truncated = truncate_to_tokens(text, max_tokens=3)
    # 截断后 token 数应小于等于 3
    assert count_tokens(truncated) <= 3
    assert len(truncated) < len(text)
