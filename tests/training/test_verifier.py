from backend.training.verifier import parse_verifier_output


def test_parse_verdict_correct():
    text = "verdict: correct\nconfidence: 0.9\nrationale: rows match"
    v = parse_verifier_output(text)
    assert v["verdict"] == "correct"
    assert v["confidence"] == 0.9
    assert "rows match" in v["rationale"]


def test_parse_verdict_partial():
    text = "verdict: partial\nconfidence: 0.5"
    v = parse_verifier_output(text)
    assert v["verdict"] == "partial"


def test_parse_verdict_unknown_fallback():
    v = parse_verifier_output("随机乱码 no markers here")
    assert v["verdict"] == "unknown"
    assert 0.0 <= v["confidence"] <= 1.0


def test_parse_verdict_bad_word_falls_back():
    v = parse_verifier_output("verdict: foo\nconfidence: bar")
    assert v["verdict"] == "unknown"
