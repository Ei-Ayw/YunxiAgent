from backend.core.config import settings


def test_tooling_settings_present():
    assert hasattr(settings, "TOOL_DEFAULT_TIMEOUT_S")
    assert hasattr(settings, "TOOL_RETRY_MAX")
    assert hasattr(settings, "TOOL_CIRCUIT_FAIL_THRESHOLD")


def test_metadata_settings_present():
    assert hasattr(settings, "METADATA_INDEX_NAME")
    assert hasattr(settings, "METADATA_BM25_K")


def test_observability_settings_present():
    assert hasattr(settings, "KAFKA_TOPIC_ARCHIVE")
    assert hasattr(settings, "KAFKA_TOPIC_FEEDBACK")
    assert hasattr(settings, "KAFKA_DLQ_TOPIC")


def test_flywheel_settings_present():
    assert hasattr(settings, "FLYWHEEL_MIN_SAMPLES_BATCH")
    assert hasattr(settings, "FLYWHEEL_VERIFIER_MODEL")