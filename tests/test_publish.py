import json

import pytest

from ifc_bench import publish

SECRET = r"C:\Users\someone\model.ifc"
COMMON = {"created": "2026-12-19T05:00:00+00:00", "complete": True, "failed": False, "versions": {"web-ifc": "1.2.3"},
          "slopifc": {"version": "0.2.1", "commit": "a" * 40, "committed": "2026-12-18T00:00:00Z", "dirty": False, "tree": "t"},
          "machine": {"os": "x", "cpu": "y", "cores": 1, "python": "3"}}


def row(**changes):
    return {"engine": "web-ifc", "what": "geometry", "threads": None, "comparable": True, "reason": None, "items": 3,
            "ms": {"median": 2.0, "min": 1.0, "max": 3.0, "count": 5}, "samples": [{"ok": True}], "memory": {"peak_bytes": 5e6}, **changes}


@pytest.fixture
def results():
    crashed = row(comparable=False, reason=f"failed: {SECRET}", items=None, ms=None, memory=None, samples=[{"ok": False, "crash": True, "error": SECRET}])
    group = {"engines": ["slopifc-python"], "count": 2, "files": 1, "fails": True, "examples": [{"file": SECRET}]}
    return {
        "data": {**COMMON, "files": 1, "reference": "ifcopenshell", "explanations": [{"id": "a", "count": 0, "verdict": "v", "reason": "r"}],
                 "totals": {"web-ifc": {"files": 1, "alone": 0, "values": 9, "differences": 1, "unexplained": 0}},
                 "groups": [{**group, "kind": "open", "engines": ["slopifc-python", "slopifc-wasm"]}]},
        "geometry": {**COMMON, "files": 1, "votes": {"agree": 1}, "engines": ["slopifc-python", "web-ifc"], "explanations": [],
                     "groups": [{**group, "kind": "missing", "report": "flagged"}, {**group, "kind": "missing", "report": "silent"},
                                {**group, "kind": "no majority", "report": "silent"}]},
        "ids": {**COMMON, "cases": 2, "engines": {"slopifc-python": {"correct": 1, "wrong": [], "errors": [SECRET]}}},
        "roundtrip": {**COMMON, "models": 1, "engines": {"web-ifc": {
            "reader": "ifcopenshell", "preserved": 0, "renumbered": [], "changed": [], "errors": [{"error": SECRET}], "unreadable": []}}},
        "speed": {**COMMON, "settings": {"repeat": 5}, "load": {"busy": False},
                  "models": [{"name": "a/b.ifc", "bytes": 10, "rows": [row(), crashed]}]},
    }


def test_the_summary_has_the_numbers_and_no_local_paths(results):
    assert publish.problems(results) == []
    found = publish.summary(results)
    assert "Users" not in json.dumps(found)
    assert found["geometry"]["engines"]["slopifc-python"] == {"missing": 4, "reported": 2, "differs": 0, "extra": 0}
    assert found["data"]["refused"] == [{"by": "slopifc-wasm", "opened_by": "slopifc-python", "files": 1}]
    assert [r["why"] for r in found["speed"]["models"][0]["rows"]] == [None, "crashed"]
    assert next(e for e in found["engines"] if e["name"] == "web-ifc")["version"] == "1.2.3"


@pytest.mark.parametrize("change, message", [
    (lambda r: r.pop("ids"), "no result for ids"),
    (lambda r: r["data"].update(complete=False), "partial run"),
    (lambda r: r["data"].pop("versions"), "engine versions"),
    (lambda r: r["data"].update(versions={"web-ifc": "9"}), "other engines"),
    (lambda r: r["data"].update(slopifc={**COMMON["slopifc"], "dirty": True}), "uncommitted"),
    (lambda r: r["data"].update(slopifc={**COMMON["slopifc"], "tree": "u"}), "different versions of slopifc"),
    (lambda r: r["speed"]["load"].update(busy=True), "busy"),
])
def test_what_can_not_be_published(results, change, message):
    change(results)
    assert any(message in problem for problem in publish.problems(results))
