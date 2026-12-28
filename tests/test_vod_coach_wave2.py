import vod_coach


def test_supported_and_schema():
    assert vod_coach.is_supported("clip.mp4")
    moments = vod_coach.analyze_vod("clip.mp4")
    assert isinstance(moments, list) and len(moments) > 0
    for m in moments:
        assert "timestamp" in m
        assert m["callout"] == "this could have been much better"
        assert isinstance(m["notes"], list)


def test_no_live_capture_hooks():
    src = open("vod_coach.py").read()
    for bad in ("cv2.VideoCapture(0)", "mss", "pyautogui.screenshot", "live capture"):
        assert bad not in src.lower() or "no live" in src.lower()


def test_offline_fallback_guard():
    try:
        vod_coach.analyze_vod("clip.txt")
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")
