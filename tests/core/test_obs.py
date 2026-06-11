from backend.core.obs import track_name, fmt_track


def test_track_name_per_track():
    assert track_name("P1") == "[P1-TOOLING]"
    assert track_name("P4") == "[P4-FLYWHEEL]"


def test_fmt_track_appends_tag():
    out = fmt_track("P3", "kafka publish ok")
    assert out == "[P3-OBS] kafka publish ok"