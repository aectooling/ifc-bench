"""Planning, statistics and reporting of `bench speed`, without engines or network."""
import sys
from pathlib import Path

import pytest

from ifc_bench import speed
from ifc_bench.engines import Engine
from ifc_bench.source import Build

EVERYTHING = frozenset({"time:open", "time:extract", "time:geometry"})


@pytest.fixture(autouse=True)
def engines(monkeypatch):
    fake = {"a": Engine("a", (), EVERYTHING), "b": Engine("b", (), frozenset({"time:open"})),
            "ifcopenshell": Engine("ifcopenshell", (), EVERYTHING)}
    monkeypatch.setattr(speed, "ENGINES", fake)
    return fake


def good(*times, items=10):
    return [{"ok": True, "ms": ms, "items": items} for ms in times]


def rows_of(**samples):
    """`what__engine=samples` to table rows."""
    return [speed.row(speed.Job(speed.ENGINES[key.split("__")[1]], key.split("__")[0]), value) for key, value in samples.items()]


def model_of(rows):
    return {"name": "house.ifc", "bytes": 2_500_000, "rows": rows, "same_items": speed.same_items(rows)}


def test_plan_skips_unsupported_operations():
    assert [(j.what, j.label) for j in speed.plan(None, "open,geometry")] == [
        ("open", "a"), ("open", "b"), ("open", "ifcopenshell"), ("geometry", "a"), ("geometry", "ifcopenshell [1 thread]")]


def test_plan_adds_a_labelled_row_for_more_threads():
    jobs = speed.plan("ifcopenshell", None, extra_threads=8)
    assert [j.label for j in jobs] == ["ifcopenshell", "ifcopenshell", "ifcopenshell [1 thread]", "ifcopenshell [8 threads]"]
    assert len(speed.plan("ifcopenshell", "geometry", extra_threads=8, threads=8)) == 1


@pytest.mark.parametrize("engines, what", [("nope", None), (None, "nope"), ("b", "geometry")])
def test_plan_rejects_bad_choices(engines, what):
    with pytest.raises(SystemExit):
        speed.plan(engines, what)


def test_rounds_are_shuffled_complete_and_repeatable():
    jobs = speed.plan(None, None)
    orders = speed.rounds(jobs, 5)
    assert orders == speed.rounds(jobs, 5)
    assert len(orders) == 5
    assert all(len(order) == len(jobs) and set(order) == set(jobs) for order in orders)
    assert len({tuple(order) for order in orders}) > 1


def test_summary():
    assert speed.summarise(good(4, 1, 3, 2)) == {"median": 2.5, "min": 1, "max": 4, "count": 4}


@pytest.mark.parametrize("samples, reason", [
    ([], "not run"),
    (good(1) + [{"ok": False, "error": "timeout after 5 s"}], "failed: timeout after 5 s"),
    (good(1, items=0), "returned nothing"),
    (good(1, items=None), "no item count"),
    (good(1) + good(1, items=11), "item count changed between samples: 10, 11"),
])
def test_rows_that_are_not_comparable_have_no_time(samples, reason):
    entry = speed.row(speed.Job(speed.ENGINES["a"], "geometry"), samples)
    assert (entry["comparable"], entry["reason"], entry["ms"], entry["items"]) == (False, reason, None, None)
    assert entry["samples"] == samples


def test_table_hides_the_time_of_a_row_that_is_not_comparable():
    text = speed.table(model_of(rows_of(geometry__a=good(1234.5), geometry__ifcopenshell=good(0.25, items=0))))
    assert "1,234.5" in text
    assert "not comparable" in text
    assert "0.2" not in text and "0.3" not in text
    assert "geometry, ifcopenshell: returned nothing" in text
    assert "item counts differ" not in text


def test_table_says_when_engines_did_different_work():
    rows = rows_of(open__a=good(1), open__b=good(2), geometry__a=good(1, items=90), geometry__ifcopenshell=good(2, items=100))
    assert speed.same_items(rows) == {"open": True, "geometry": False}
    text = speed.table(model_of(rows))
    assert "geometry: item counts differ" in text
    assert "open: item counts differ" not in text
    assert " 90 " in text and " 100 " in text


def test_memory_is_reported_over_the_baseline():
    baseline = {"ok": True, "peak_bytes": 30_000_000, "cores_busy": 1}
    memory = speed.memory_of({"ok": True, "peak_bytes": 250_000_000, "cores_busy": 3.2}, baseline)
    assert memory["increase_bytes"] == 220_000_000
    text = speed.table(model_of([speed.row(speed.Job(speed.ENGINES["a"], "geometry"), good(1), memory)]))
    assert "250" in text and "220" in text
    assert "3.2 cores busy" in text
    assert "baseline failed" in speed.memory_of({"ok": True, "peak_bytes": 1}, {"ok": False, "error": "x"})["error"]


# `watch` runs a stand-in adapter: a process that starts another one, as the Windows venv launcher does.
def adapter(body):
    inner = f"import sys, time; {body}; print('@@{{\"ok\": true, \"ms\": 1, \"items\": 1}}')"
    outer = f"import subprocess, sys; sys.exit(subprocess.run([sys.executable, '-c', {inner!r}]).returncode)"
    return Engine("a", (sys.executable, "-c", outer), EVERYTHING)


def watch(body, timeout):
    here = Path(__file__)
    return speed.watch(adapter(body), Build(here.parent, {}), here, "open", here, timeout)


# Windows still knows the peak of a finished process; elsewhere it has to last long enough to be seen.
HOLD = "" if sys.platform == "win32" else "; time.sleep(0.3)"


def test_watch_counts_the_memory_of_child_processes():
    small = watch("time.sleep(0.3)", 60)
    large = watch("time.sleep(0.3); x = bytearray(200_000_000); x[::4096] = b'1' * len(x[::4096])" + HOLD, 60)
    assert large["ok"]
    assert 190_000_000 < large["peak_bytes"] - small["peak_bytes"] < 260_000_000


def test_watch_stops_the_whole_tree_at_the_timeout():
    result = watch("time.sleep(60)", 1)
    assert result == {"ok": False, "error": "timeout after 1 s", "timeout": True}
