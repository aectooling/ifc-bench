import sys
from pathlib import Path

import pytest

from ifc_bench import run
from ifc_bench.engines import Engine
from ifc_bench.source import Build, SourceError


def engine(script: str) -> Engine:
    return Engine("made-up", (sys.executable, "-c", script), frozenset())


@pytest.fixture
def call(tmp_path):
    return lambda script, timeout=30: run.call(engine(script), Build(tmp_path, {}), "data", tmp_path / "m.ifc", timeout=timeout)


def test_the_last_result_line_counts(call):
    assert call("print('@@{\"ok\": false}'); print('noise'); print('@@{\"ok\": true}')") == {"ok": True}


@pytest.mark.parametrize("script", ["print('hello')", "raise SystemExit(3)", "print('@@{\"ok\": true}'); raise SystemExit(3)"])
def test_no_result_or_a_bad_exit_is_a_crash(call, script):
    result = call(script)
    assert result["crash"] and not result["ok"]


def test_timeout(call):
    assert call("import time; time.sleep(60)", timeout=0.5)["timeout"]


def test_missing_program_says_so(tmp_path):
    with pytest.raises(SourceError, match="no-such-program"):
        run.call(Engine("x", ("no-such-program",), frozenset()), Build(tmp_path, {}), "data", Path("m.ifc"))
