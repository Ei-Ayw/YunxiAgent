"""
P3: feedback_scorer maps user ratings to Langfuse scores.
"""
from backend.services.feedback_scorer import rating_to_score


def test_up_is_positive():
    assert rating_to_score("up") == 1.0


def test_down_is_negative():
    assert rating_to_score("down") == -1.0


def test_numeric_in_range():
    assert rating_to_score("3") == 0.0
    assert rating_to_score("5") == 1.0
    assert rating_to_score("1") == -1.0


def test_unknown_rating_returns_zero():
    assert rating_to_score("weird") == 0.0
