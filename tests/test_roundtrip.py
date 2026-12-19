"""Comparison of a model with its saved copy, without engines or network."""
from argparse import Namespace
from copy import deepcopy
from pathlib import Path

import pytest

from ifc_bench import roundtrip
from ifc_bench.corpus import Model
from ifc_bench.engines import ENGINES, Engine
from ifc_bench.source import Build

MODEL = {
    "ok": True, "schema": "IFC4", "count": 2, "types": {"IFCWALL": 1, "IFCCARTESIANPOINT": 1},
    "products": [[1, "IFCWALL", "guid", "Wall"]],
    "rows": {"1": ["IFCWALL", [["s", "guid"], None, ["s", "Wall"], ["#", 2]]],
             "2": ["IFCCARTESIANPOINT", [["l", [["r", "0.1"], ["r", "0.0"]]]]]}}
BAD = {"ok": False, "error": "can't parse"}


def edited(change):
    copy = deepcopy(MODEL)
    change(copy)
    return copy


def renumber(model):
    model["products"][0][0] = 7
    model["rows"] = {"7": model["rows"]["1"], "8": model["rows"]["2"]}


@pytest.mark.parametrize("a, b, equal", [
    (["r", "0.1"], ["r", "0.10000000000000002"], True), (["r", "0.1"], ["r", "0.1000001"], False),
    (["r", "0.0"], ["r", "1e-300"], False), (["r", "1.0"], ["i", 1], False), (["s", "0.1"], ["s", "0.10"], False),
    (["b", False], ["b", None], False), (None, ["l", []], False),
    (["l", [["r", "1.0"]]], ["l", [["r", "1.0"], ["r", "2.0"]]], False),
    (["t", "IFCREAL", [["r", "1.0"]]], ["t", "IFCREAL", [["r", "1.0000000000000002"]]], True),
    (["t", "IFCREAL", [["r", "1.0"]]], ["t", "IFCLABEL", [["r", "1.0"]]], False),
])
def test_same(a, b, equal):
    assert roundtrip.same(a, b) is equal and roundtrip.same(b, a) is equal


def test_unchanged_model():
    assert roundtrip.compare(MODEL, deepcopy(MODEL)) == (False, [])


@pytest.mark.parametrize("change, message", [
    (lambda m: m["rows"]["1"][1].__setitem__(2, ["s", "Wall "]), '#1 IFCWALL[2]: ["s", "Wall"] -> ["s", "Wall "]'),
    (lambda m: m["rows"]["1"][1].__setitem__(3, ["#", 1]), '#1 IFCWALL[3]: ["#", 2] -> ["#", 1]'),
    (lambda m: m["rows"]["2"][1][0][1].reverse(), "#2 IFCCARTESIANPOINT[0]: "),
    (lambda m: m["rows"]["1"][1].pop(), "#1: IFCWALL with 4 attributes -> IFCWALL with 3"),
    (lambda m: m.update(schema="IFC4X3"), "schema: IFC4 -> IFC4X3"),
    (lambda m: m.update(count=3), "count: 2 -> 3"),
])
def test_one_change_is_caught(change, message):
    renumbered, found = roundtrip.compare(MODEL, edited(change))
    assert not renumbered and len(found) == 1 and found[0].startswith(message)


def test_renumbered_ids_are_not_a_change():
    assert roundtrip.compare(MODEL, edited(renumber)) == (True, [])


def test_renumbered_model_still_compares_products():
    def change(model):
        renumber(model)
        model["products"][0][3] = None
    assert roundtrip.compare(MODEL, edited(change)) == (
        True, ['product lost: ["IFCWALL", "guid", "Wall"]', 'product added: ["IFCWALL", "guid", null]'])


def test_lost_entity_is_caught():
    def change(model):
        del model["rows"]["2"], model["types"]["IFCCARTESIANPOINT"]
        model["count"] = 1
    assert roundtrip.compare(MODEL, edited(change))[1] == ["count: 2 -> 1", "IFCCARTESIANPOINT: 1 -> 0 entities"]


def test_reader_is_never_the_writer():
    ios, slop = ENGINES["ifcopenshell"], ENGINES["slopifc-python"]
    other_binding, other = Engine("slop2", (), frozenset(), "wasm"), Engine("other", (), frozenset())
    assert roundtrip.reader_for(slop, ios) is ios
    assert roundtrip.reader_for(ios, ios) is slop
    assert roundtrip.reader_for(other_binding, slop) is ios
    assert roundtrip.reader_for(other, slop) is slop


@pytest.fixture
def bench(monkeypatch, tmp_path):
    """Runs main() on one model; `saved` and `read` map an engine to the result of that step."""
    def start(writers, saved=None, read=None, original=MODEL):
        bodies = []
        source_file = tmp_path / "model.ifc"
        select = roundtrip.engines.select
        monkeypatch.setattr(roundtrip.engines, "select", lambda names, needs: writers if needs == "save" else select(names, needs))
        monkeypatch.setattr(roundtrip.corpus, "models", lambda *a: [Model("c", "model.ifc", source_file, 1)])
        monkeypatch.setattr(roundtrip.source, "build", lambda path, bindings: Build(path, {}))
        monkeypatch.setattr(roundtrip.run, "write_result", lambda name, build, body: bodies.append((name, body)))
        monkeypatch.setattr(roundtrip, "TMP", tmp_path / "tmp")
        last = {}

        def call(engine, build, operation, file, *options, timeout):
            if operation == "save":
                assert Path(options[1]).is_relative_to(tmp_path / "tmp")
                Path(options[1]).write_text("x")
                last["writer"] = engine.name
                return (saved or {}).get(engine.name, {"ok": True})
            return original if file == source_file else (read or {}).get(last["writer"], MODEL)

        monkeypatch.setattr(roundtrip.run, "call", call)
        args = Namespace(engines=None, reader="ifcopenshell", corpus=None, match=None, max_mb=None, jobs=1, timeout=1)
        code = roundtrip.main(args, Path("."))
        assert list((tmp_path / "tmp").iterdir()) == []  # temporary files are gone
        (name, body), = bodies
        assert name == "roundtrip" and body["models"] == 1
        return code, body["engines"]

    return start


SLOP = Engine("slop", (), frozenset({"save"}), "python")
OTHER = Engine("other", (), frozenset({"save"}))
CHANGED = edited(lambda m: m["rows"]["1"][1].__setitem__(2, None))


def test_clean_run(bench):
    code, engines = bench([SLOP, OTHER])
    assert code == 0 and [e["preserved"] for e in engines.values()] == [1, 1]


def test_changed_attribute_fails_slopifc_only(bench):
    code, engines = bench([SLOP, OTHER], read={"slop": CHANGED})
    assert code == 1 and engines["slop"]["changed"][0]["total"] == 1 and engines["other"]["preserved"] == 1
    code, engines = bench([SLOP, OTHER], read={"other": CHANGED})
    assert code == 0 and engines["other"]["changed"][0]["model"] == "c/model.ifc"


def test_renumbered_is_reported_but_passes(bench):
    code, engines = bench([SLOP], read={"slop": edited(renumber)})
    assert code == 0 and engines["slop"]["renumbered"] == ["c/model.ifc"] and engines["slop"]["preserved"] == 0


@pytest.mark.parametrize("step, results", [("save", {"saved": {"slop": BAD}}), ("read", {"read": {"slop": BAD}})])
def test_error_fails(bench, step, results):
    code, engines = bench([SLOP], **results)
    assert code == 1 and engines["slop"]["errors"] == [{"model": "c/model.ifc", "step": step, "error": "can't parse"}]


def test_unreadable_original_is_not_compared(bench):
    code, engines = bench([SLOP], original=BAD, saved={"slop": BAD})
    assert code == 0 and engines["slop"]["unreadable"][0]["save_error"] == "can't parse"
    code, engines = bench([SLOP], original=BAD, saved={"slop": {**BAD, "crash": True}})
    assert code == 1 and engines["slop"]["errors"][0]["step"] == "save"
