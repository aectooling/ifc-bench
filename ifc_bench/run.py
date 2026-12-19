"""Run one adapter call in a fresh process, and write result files."""
from __future__ import annotations

import json
import os
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import psutil

from .engines import Engine
from .source import Build, SourceError

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"


def long_path(path: Path) -> str:
    """Some corpus paths exceed the 260 characters Windows allows by default."""
    text = str(path.resolve())
    return "\\\\?\\" + text if os.name == "nt" and len(text) > 240 and not text.startswith("\\\\?\\") else text


def call(engine: Engine, build: Build, operation: str, file: Path, *options: str, timeout: float = 600) -> dict:
    """The adapter's JSON result. Never raises for an engine failure: `ok` is False and `error` says why."""
    process = start([*engine.command, operation, long_path(file), *options], build)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill(process)
        return {"ok": False, "error": f"timeout after {timeout:g} s", "timeout": True}
    return parse_result(stdout, stderr, process.returncode)


def start(command: list[str], build: Build) -> subprocess.Popen:
    try:
        return subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=build.env())
    except FileNotFoundError:
        raise SourceError(f"{command[0]} not found on PATH") from None


def kill(process: subprocess.Popen) -> None:
    """Ends the process and everything it started."""
    try:
        members = [*psutil.Process(process.pid).children(recursive=True), process]
    except psutil.Error:
        members = [process]
    for member in members:
        try:
            member.kill()
        except (psutil.Error, OSError):
            pass
    process.communicate()


def parse_result(stdout: bytes, stderr: bytes, code: int) -> dict:
    lines = [line for line in stdout.decode("utf-8", "replace").splitlines() if line.startswith("@@")]
    if code or not lines:
        return {"ok": False, "crash": True, "error": f"{'crashed after its result' if lines else 'no result'}, exit code {code}: {stderr.decode('utf-8', 'replace')[-400:].strip()}"}
    return json.loads(lines[-1][2:])


def machine() -> dict[str, object]:
    return {"os": platform.platform(), "cpu": platform.processor(), "cores": os.cpu_count(), "python": platform.python_version()}


def write_result(name: str, build: Build, body: dict) -> Path:
    """Results are local and git-ignored. Each one says exactly what it measured."""
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{name}.json"
    record = {"name": name, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "slopifc": build.info, "machine": machine(), **body}
    path.write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")
    return path
