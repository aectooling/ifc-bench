from ifc_bench import report

COMMON = {"created": "2026-12-19T05:00:00+00:00", "slopifc": {"commit": "a" * 40, "dirty": True, "tree": "t"}, "complete": True, "failed": False}


def test_missing_results_say_which_command_to_run():
    page = report.render({})
    for name in report.SECTIONS:
        assert f"uv run bench {name}" in page


def test_text_from_files_is_escaped():
    result = {**COMMON, "cases": 1, "engines": {"ifcopenshell": {
        "correct": 0, "errors": [], "wrong": [{"case": "<script>.ids", "expected": "pass", "got": "fail"}]}}}
    page = report.render({"ids": result})
    assert "&lt;script&gt;.ids" in page and "<script>" not in page
    assert "with uncommitted changes" in page


def test_incomparable_speed_shows_the_reason_and_no_time():
    row = {"engine": "web-ifc", "what": "geometry", "threads": None, "comparable": False, "reason": "returned nothing", "ms": None, "items": None, "memory": None}
    result = {**COMMON, "settings": {"repeat": 5}, "load": {"busy": True, "cpu_percent": 80.0},
              "models": [{"name": "a/b.ifc", "bytes": 1_000_000, "rows": [row], "same_items": {"geometry": False}}]}
    page = report.render({"speed": result})
    assert "not comparable" in page and "returned nothing" in page
    assert "not reliable" in page and "cover different work" in page
