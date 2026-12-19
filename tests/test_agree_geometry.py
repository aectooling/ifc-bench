"""Voting on hand-made `geometry` results, and the whole command with made-up adapters."""
import copy
import json
from argparse import Namespace
from pathlib import Path

import pytest

from ifc_bench import agree, agree_geometry
from ifc_bench.corpus import Model
from ifc_bench.engines import Engine
from ifc_bench.source import Build


def box(x, y, z, at=0.0, entity="IFCWALL", triangles=12) -> dict:
    return {"type": entity, "triangles": triangles, "volume": x * y * z, "min": [at, 0.0, 0.0], "max": [at + x, y, z]}


def model() -> dict:
    return {"1": box(4, 0.2, 3), "2": box(5, 5, 0.2, entity="IFCSLAB"), "3": box(0.1, 0.1, 0.1, entity="IFCMEMBER")}


def votes(**products) -> dict[int, tuple]:
    return {v["id"]: (v["kind"], v["engines"]) for v in agree_geometry.vote(products)}


def test_unchanged_engines_agree():
    assert {kind for kind, _ in votes(a=model(), b=model(), c=model()).values()} == {"agree"}


def test_tolerances():
    wall = box(4, 0.2, 3)
    assert agree_geometry.same_shape(wall, box(4, 0.2, 3, at=0.019))  # 0.5% of 4 m
    assert not agree_geometry.same_shape(wall, box(4, 0.2, 3, at=0.021))
    sideways = wall | {"min": [0.0, 0.02, 0.0], "max": [4.0, 0.22, 3.0]}
    assert not agree_geometry.same_shape(wall, sideways)  # 2 cm is a lot for its thickness
    assert agree_geometry.same_shape(wall, wall | {"min": [0.0, 0.0, -0.025], "max": [4.0, 0.2, 3.025]})  # 2% taller
    assert not agree_geometry.same_shape(wall, wall | {"volume": float("nan")})
    assert agree_geometry.same_shape(box(0.1, 0.1, 0.1), box(0.1, 0.1, 0.1, at=0.0049))  # 5 mm
    assert not agree_geometry.same_shape(box(0.1, 0.1, 0.1), box(0.1, 0.1, 0.1, at=0.0051))
    assert agree_geometry.same_shape(wall, wall | {"volume": -2.4 * 0.98})  # winding, and 2%
    assert not agree_geometry.same_shape(wall, wall | {"volume": 2.4 * 0.96})


def move(p): p["1"]["min"][0] += 0.2; p["1"]["max"][0] += 0.2
def lighter(p): p["1"]["volume"] *= 0.9
def drop(p): del p["1"]


@pytest.mark.parametrize("fault, kind", [(move, "differs"), (lighter, "differs"), (drop, "missing")])
@pytest.mark.parametrize("engine", ["a", "b", "c"])
def test_a_fault_is_blamed_on_its_engine(fault, kind, engine):
    products = {name: model() for name in "abc"}
    fault(products[engine])
    found = votes(**products)
    assert found[1] == (kind, (engine,))
    assert found[2][0] == found[3][0] == "agree"


def test_other_verdicts():
    moved, dropped, odd = model(), model(), model()
    move(moved), drop(dropped), lighter(odd)
    assert votes(a=model(), b=dropped, c=dropped)[1] == ("extra", ("a",))
    assert votes(a=model(), b=moved, c=odd)[1] == ("no majority", ("a", "b", "c"))
    assert votes(a=model(), b=moved)[1] == ("too few engines", ("a", "b"))
    assert votes(a=model(), b=model(), c=moved, d=dropped)[1] == ("no majority", ("a", "b", "c", "d"))


def test_types_drawn_by_convention_are_ignored():
    assert votes(a={"7": box(1, 1, 1, entity="IFCSPACE")}, b={}) == {}
    wall, site = {"7": box(1, 1, 1)}, {"7": box(1, 1, 1, entity="IFCSITE")}
    assert votes(a=site, b=wall, c=wall) != {}  # one engine's wrong type doesn't hide the product


def test_slopifc_report():
    products = {"slopifc-python": {}, "b": {"1": box(1, 1, 1)}, "c": {"1": box(1, 1, 1)}}
    [verdict] = agree_geometry.vote(products)
    judge = lambda flagged, truncated: agree_geometry.judge_slopifc(verdict, "slopifc-python", flagged, truncated)
    assert judge([], False) == {"missed": True, "report": "silent"}
    assert judge([1], True) == {"missed": True, "report": "flagged"}
    assert judge([2], True) == {"missed": True, "report": "list truncated"}
    [verdict] = agree_geometry.vote(products | {"b": {}})  # only c has it
    assert judge([], False) == {"missed": False, "report": None}
    [verdict] = agree_geometry.vote(products | {"slopifc-python": {"1": box(1, 1, 2)}})
    assert judge([], False) == {"missed": False, "report": "silent"}


def ok(products, flagged=()) -> dict:
    return {"ok": True, "products": products, "flagged": list(flagged), "flagged_truncated": False}


def nudge(p): p["1"]["max"][0] += 1e-5
def retriangulate(p): p["1"]["triangles"] += 2
def grow(p): p["1"]["volume"] += 1e-3
def undefined(p): p["1"]["volume"] = float("nan")


@pytest.mark.parametrize("fault, what", [(nudge, "bounds"), (retriangulate, "triangles"), (grow, "volume"), (undefined, "volume"), (drop, "missing")])
def test_bindings_must_be_identical(fault, what):
    changed = model()
    fault(changed)
    assert [d["what"] for d in agree_geometry.compare_bindings(ok(model()), ok(changed))] == [what]
    assert list(agree_geometry.compare_bindings(ok(model()), ok(model()))) == []


def test_single_precision_is_recognised():
    near, far = box(1, 1, 1, at=13.0), box(1, 1, 1, at=13.0)
    far["max"][0] += 2e-6
    [difference] = agree_geometry.compare_bindings(ok({"1": near}), ok({"1": far}))
    assert difference["cause"] == "single precision"
    far["max"][0] += 2e-5
    [difference] = agree_geometry.compare_bindings(ok({"1": near}), ok({"1": far}))
    assert difference["cause"] is None
    [difference] = agree_geometry.compare_bindings(ok({"1": near}), ok({}, flagged=[1]))
    assert (difference["what"], difference["cause"]) == ("missing", "flagged")


# --- the command ------------------------------------------------------------------------------

@pytest.fixture
def bench(monkeypatch):
    """main() over one file with made-up answers: (engine, *options) -> adapter result."""
    written = {}

    def start(answers, entries=()):
        names = list(dict.fromkeys(key[0] for key in answers))
        chosen = [Engine(n, (), frozenset({"geometry", "origin"}), "python" if agree.is_slopifc(n) else None) for n in names]
        monkeypatch.setattr(agree_geometry.engines, "select", lambda names, needs: chosen)
        monkeypatch.setattr(agree_geometry, "build", lambda path, chosen: Build(path, {}))
        monkeypatch.setattr(agree.corpus, "models", lambda *a: [Model("c", "m.ifc", Path("m.ifc"), 1)])
        monkeypatch.setattr(agree.Reviewed, "load", classmethod(lambda cls, command: cls(list(entries), command)))
        monkeypatch.setattr(agree_geometry.run, "call", lambda engine, built, operation, file, *options, timeout:
                            copy.deepcopy(answers[(engine.name, *options)]))
        monkeypatch.setattr(agree_geometry.run, "write_result", lambda name, built, body: written.update(json.loads(json.dumps(body))))
        args = Namespace(engines=None, corpus=None, match=None, max_mb=None, jobs=2, timeout=1, binding="slopifc-python")
        return agree_geometry.main(args, Path(".")), written

    return start


S, I, W = ("slopifc-python",), ("ifcopenshell",), ("web-ifc",)


def test_command_passes_when_all_agree(bench):
    code, body = bench({S: ok(model()), I: ok(model()), W: ok(model())})
    assert code == 0 and body["votes"] == {"agree": 3} and body["groups"] == []


def test_silent_miss_fails_and_comes_first(bench):
    ours = model()
    move(ours), ours.pop("2")
    code, body = bench({S: ok(ours), I: ok(model()), W: ok(model())})
    assert code == 1
    assert [(g["kind"], g["missed"], g["report"]) for g in body["groups"]] == [("missing", True, "silent"), ("differs", False, "silent")]


def test_any_difference_from_the_only_other_engine_fails(bench):
    for fault in (drop, lighter):
        ours = model()
        fault(ours)
        assert bench({S: ok(ours, flagged=[1]), I: ok(model())})[0] == 1


def test_explained_differences_pass_but_are_counted(bench):
    ours = model()
    drop(ours)
    entry = {"id": "known", "command": "geometry", "engines": ["slopifc-*"], "kind": "missing", "file": "c/m.ifc",
             "entity": "IFCWALL", "reason": "r", "verdict": "convention"}
    code, body = bench({S: ok(ours), I: ok(model()), W: ok(model())}, [entry, entry | {"id": "old", "entity": "IFCDOOR"}])
    assert code == 0 and body["explanations"][0]["count"] == 1 and body["stale"] == ["old"]


def test_another_engine_alone_does_not_fail(bench):
    theirs = model()
    move(theirs)
    assert bench({S: ok(model()), I: ok(theirs), W: ok(model())})[0] == 0


@pytest.mark.parametrize("what", ["crash", "timeout"])
def test_a_slopifc_crash_always_fails(bench, what):
    broken = {"ok": False, what: True, "error": "gone"}
    code, body = bench({S: broken, I: ok(model()), W: ok(model())})
    assert code == 1 and body["failures"][0]["what"] == what
    assert bench({S: ok(model()), I: broken, W: ok(model())})[0] == 0


def test_rejecting_a_file_fails_only_for_the_minority(bench):
    rejects = {"ok": False, "error": "bad file"}
    assert bench({S: rejects, I: ok(model()), W: ok(model())})[0] == 1
    assert bench({S: rejects, I: rejects, W: ok(model())})[0] == 0
    assert bench({S: rejects})[0] == 1  # nothing was compared


def test_rebased_result_is_used_when_there_is_nothing_else(bench):
    code, body = bench({S: ok({}), (*S, "--origin"): ok(model()), I: ok(model()), W: ok(model())})
    assert code == 1 and [e["kind"] for e in body["errors"]] == ["origin"] and body["votes"] == {"agree": 3}


def test_bindings_are_one_vote_and_are_compared(bench):
    changed = model()
    nudge(changed)
    wasm = ("slopifc-wasm",)
    answers = {S: ok(model()), (*S, "--origin"): ok(model()), wasm: ok(model()), (*wasm, "--origin"): ok(model()), I: ok(model())}
    code, body = bench(answers)
    assert code == 0 and body["engines"] == ["slopifc-python", "ifcopenshell"] and body["bindings"]["groups"] == []
    code, body = bench(answers | {(*wasm, "--origin"): ok(changed)})
    [group] = body["bindings"]["groups"]
    assert code == 1 and (group["what"], group["mode"], group["engines"]) == ("bounds", "origin", ["slopifc-python", "slopifc-wasm"])
