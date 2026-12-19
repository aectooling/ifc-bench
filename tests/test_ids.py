"""Scoring of IDS verdicts, without engines or network."""
from argparse import Namespace
from pathlib import Path

import pytest

from ifc_bench import ids
from ifc_bench.corpus import Model
from ifc_bench.engines import Engine
from ifc_bench.source import Build

PASS, FAIL, SKIPPED = ({"ok": True, "specifications": [s]} for s in ("pass", "fail", "skipped"))
REJECTED = {"ok": False, "invalid": True, "error": "bad IDS"}
CRASH = {"ok": False, "crash": True, "error": "no result"}
RIGHT = {"entity/pass-a.ids": PASS, "entity/fail-b.ids": FAIL, "ids/invalid-c.ids": REJECTED}


@pytest.fixture
def bench(monkeypatch):
    """Runs main() with made-up answers: engine -> case -> adapter result."""
    written = []

    def start(answers):
        chosen = [Engine(name, (), frozenset({"ids"}), "python" if name == "slop" else None) for name in answers]
        models = [Model("buildingsmart-ids", f"TestCases/{case}", Path(case), 1) for case in RIGHT]
        monkeypatch.setattr(ids.engines, "select", lambda names, needs: chosen)
        monkeypatch.setattr(ids.corpus, "models", lambda *a, **k: models)
        monkeypatch.setattr(ids.source, "build", lambda path, bindings: Build(path, {}))
        monkeypatch.setattr(ids.run, "write_result", lambda name, build, body: written.append((name, body)))

        def call(engine, build, operation, file, option, path, timeout):
            assert (operation, option, Path(path).stem) == ("ids", "--ids", file.stem)
            return answers[engine.name][f"{file.parent.name}/{file.stem}.ids"]

        monkeypatch.setattr(ids.run, "call", call)
        code = ids.main(Namespace(engines=None, match=None, jobs=2, timeout=1), Path("."))
        (name, body), = written
        assert name == "ids"
        return code, body

    return start


@pytest.mark.parametrize("result, expected", [
    (PASS, "pass"), (FAIL, "fail"), (SKIPPED, "skipped"), (REJECTED, "rejected"), (CRASH, "error"),
    ({"ok": True, "specifications": ["pass", "fail", "skipped"]}, "fail"),
    ({"ok": True, "specifications": ["skipped", "pass"]}, "pass"),
    ({"ok": True, "specifications": ["pass", "unsupported_pattern"]}, "undecided"),
])
def test_outcome(result, expected):
    assert ids.outcome(result) == expected


def test_clean_run(bench):
    code, body = bench({"slop": RIGHT, "other": RIGHT})
    assert code == 0
    assert body["cases"] == 3 and body["expected"] == {"pass": 1, "fail": 1, "invalid": 1}
    assert body["engines"]["slop"] == {"correct": 3, "rejected": 1, "wrong": [], "errors": []}
    assert body["disagreements"] == []


@pytest.mark.parametrize("case, answer, got", [
    ("entity/pass-a.ids", FAIL, "fail"), ("entity/fail-b.ids", PASS, "pass"), ("ids/invalid-c.ids", PASS, "pass"),
    ("entity/pass-a.ids", REJECTED, "rejected"), ("entity/pass-a.ids", SKIPPED, "skipped"),
])
def test_one_wrong_verdict_is_caught(bench, case, answer, got):
    code, body = bench({"slop": {**RIGHT, case: answer}, "other": RIGHT})
    wanted = case.split("/")[1].split("-")[0]
    assert code == 1
    assert body["engines"]["slop"]["correct"] == 2
    assert body["engines"]["slop"]["wrong"] == [{"case": case, "expected": wanted, "got": got}]
    assert [d["case"] for d in body["disagreements"]] == [case]


def test_failing_an_invalid_ids_is_right(bench):
    code, body = bench({"slop": {**RIGHT, "ids/invalid-c.ids": FAIL}})
    assert code == 0 and body["engines"]["slop"]["rejected"] == 0


def test_both_engines_wrong_is_not_agreement_on_the_truth(bench):
    flipped = {**RIGHT, "entity/fail-b.ids": PASS}
    code, body = bench({"slop": flipped, "other": flipped})
    assert code == 1 and body["disagreements"] == []
    assert len(body["engines"]["slop"]["wrong"]) == len(body["engines"]["other"]["wrong"]) == 1


def test_crash_is_an_error(bench):
    code, body = bench({"slop": {**RIGHT, "entity/pass-a.ids": CRASH}})
    assert code == 1
    assert body["engines"]["slop"]["errors"] == [{"case": "entity/pass-a.ids", "expected": "pass", "error": "no result"}]


def test_other_engines_do_not_fail_the_command(bench):
    code, body = bench({"slop": RIGHT, "other": {**RIGHT, "entity/pass-a.ids": CRASH, "entity/fail-b.ids": PASS}})
    assert code == 0
    assert len(body["engines"]["other"]["wrong"]) == len(body["engines"]["other"]["errors"]) == 1
