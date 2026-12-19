"""Shared by `bench data` and `bench geometry`: options, reviewed differences, grouping.

A difference is a plain dict. Both commands use these keys: `kind`, `file`
("corpus/path"), `engines` (tuple), `id`, `entity`, `fails`; each adds its own.
"""
from __future__ import annotations

import json
import sys
import threading
import tomllib
from concurrent.futures import ThreadPoolExecutor
from fnmatch import fnmatchcase
from pathlib import Path

from . import corpus, engines, source

DIFFERENCES = Path(__file__).resolve().parents[1] / "differences.toml"
VERDICTS = ("convention", "slopifc gap", "other engine", "open question")
NOT_MATCHERS = {"id", "command", "engines", "reason", "verdict"}
EXAMPLES = 5  # kept per group
LARGE, LARGE_JOBS = 20_000_000, 3  # bytes, and how many such files to work on at once


def add_arguments(parser) -> None:
    parser.add_argument("--engines", help="comma-separated; default: all that support the operation")
    parser.add_argument("--corpus", help="comma-separated corpus names; default: all")
    parser.add_argument("--match", help="only files whose path contains this text")
    parser.add_argument("--max-mb", type=float, help="skip larger files")
    parser.add_argument("--jobs", type=int, default=8, help="files in progress at once (default: 8)")
    parser.add_argument("--timeout", type=float, default=600, help="seconds per adapter call (default: 600)")


def is_full(args) -> bool:
    """Only a run over every engine and file can tell that an entry of differences.toml is stale."""
    return not (args.engines or args.corpus or args.match or args.max_mb)


def is_slopifc(engine: str) -> bool:
    return engine.startswith("slopifc")


def build(path: Path, chosen: list[engines.Engine]) -> source.Build:
    return source.build(path, tuple(b for b in source.BINDINGS if b in {e.binding for e in chosen}))


def each_file(work, args) -> list:
    """`work(model)` for every selected file in a thread pool. Large files first, and few at a time: their results take gigabytes."""
    models = sorted(corpus.models(args.corpus, args.match, args.max_mb), key=lambda m: -m.size)
    large = [m for m in models if m.size > LARGE]
    found = []
    for part, jobs in ((large, min(LARGE_JOBS, args.jobs)), (models[len(large):], args.jobs)):
        with ThreadPoolExecutor(jobs) as pool:
            for result in pool.map(work, part):
                found.append(result)
                if sys.stderr.isatty():
                    print(f"\r{len(found)}/{len(models)} files ", end="", file=sys.stderr, flush=True)
    return found


def failed_hard(result: dict) -> bool:
    """A crash or timeout, which is never just a difference. An adapter that reports an error did not crash."""
    return bool(result.get("crash") or result.get("timeout"))


def failure(engine: engines.Engine, name: str, result: dict) -> dict | None:
    if failed_hard(result):
        return {"engine": engine.name, "file": name, "what": "timeout" if result.get("timeout") else "crash",
                "error": result["error"], "fails": is_slopifc(engine.name)}
    return None


class Reviewed:
    """The entries of differences.toml for one command, and how often each one matched.

    Every key of an entry other than id, command, engines, reason and verdict is a
    matcher: a pattern (* and ?) or a list of patterns for the difference's key of
    the same name; `ids` is a list of the entities it may be about. `engines` must describe the engines of the difference exactly:
    each of them fits a pattern, and no pattern is left over.
    """

    def __init__(self, entries: list[dict], command: str):
        for entry in entries:
            missing = {"id", "command", "engines", "reason", "verdict"} - entry.keys()
            if missing or entry["verdict"] not in VERDICTS or not entry.keys() - NOT_MATCHERS:
                raise SystemExit(f"differences.toml: bad entry {entry.get('id')!r}: needs an id, command, engines, reason, "
                                 f"a verdict ({', '.join(VERDICTS)}) and at least one matcher")
        ids = [entry["id"] for entry in entries]
        if len(set(ids)) != len(ids):
            raise SystemExit("differences.toml: every id must be unique")
        self.entries = [entry for entry in entries if entry["command"] == command]
        self.fields = sorted({key for entry in self.entries for key in entry.keys() - NOT_MATCHERS})
        self.counts = {entry["id"]: 0 for entry in self.entries}
        self._seen: dict[tuple, str | None] = {}

    @classmethod
    def load(cls, command: str) -> Reviewed:
        return cls(tomllib.loads(DIFFERENCES.read_text(encoding="utf-8")).get("difference", []), command)

    def explain(self, difference: dict) -> str | None:
        difference = {**difference, "ids": difference.get("id")}  # an entry's own `id` is its name
        key = (difference["engines"], *(str(difference.get(field)) for field in self.fields))
        if key not in self._seen:
            self._seen[key] = next((e["id"] for e in self.entries if _matches(e, difference)), None)
        return self._seen[key]

    def summary(self) -> list[dict]:
        return [{"id": e["id"], "verdict": e["verdict"], "reason": e["reason"], "count": self.counts[e["id"]]} for e in self.entries]

    def stale(self) -> list[str]:
        return [name for name, count in self.counts.items() if not count]


def _matches(entry: dict, difference: dict) -> bool:
    patterns, names = entry["engines"], difference["engines"]
    if not all(any(fnmatchcase(n, p) for p in patterns) for n in names) or not all(any(fnmatchcase(n, p) for n in names) for p in patterns):
        return False
    for key in entry.keys() - NOT_MATCHERS:
        value = difference.get(key)
        wanted = entry[key] if isinstance(entry[key], list) else [entry[key]]
        if value is None or not any(fnmatchcase(str(value), str(w)) for w in wanted):
            return False
    return True


class Groups:
    """Collects differences under a key, keeping the count, the files and a few examples."""

    def __init__(self, reviewed: Reviewed, common: tuple[str, ...]):
        self.reviewed = reviewed
        self.common = common  # the keys that all differences of a group share
        self.groups: dict[tuple, dict] = {}
        self._lock = threading.Lock()

    def add(self, difference: dict, *key) -> None:
        with self._lock:
            self._add(difference, key)
            if difference["explained"]:
                self.reviewed.counts[difference["explained"]] += 1

    def _add(self, difference: dict, key: tuple) -> None:
        group = self.groups.setdefault((difference["explained"], difference["engines"], difference["kind"], *key), {
            **{name: difference.get(name) for name in self.common}, "count": 0, "fails": False, "files": set(), "examples": []})
        for name in self.common:
            if group[name] != difference.get(name):
                group[name] = None
        group["count"] += 1
        group["fails"] |= difference["fails"]
        group["files"].add(difference["file"])
        if len(group["examples"]) < EXAMPLES:
            group["examples"].append({k: v for k, v in difference.items() if k not in (*self.common, "fails")})

    def result(self, first=lambda group: 0) -> list[dict]:
        """Failing groups first, then the other unexplained ones, then the explained; `first` orders within those."""
        rows = [{**group, "files": len(group["files"])} for group in self.groups.values()]
        return sorted(rows, key=lambda g: (not g["fails"], g["explained"] is not None, first(g), -g["count"]))


def cut(value: object, length: int = 160) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= length else text[:length - 3] + "..."


def print_ending(reviewed: Reviewed, failures: list[dict], stale: list[str]) -> None:
    for entry in sorted(reviewed.summary(), key=lambda e: -e["count"]):
        if entry["count"]:
            print(f"  explained {entry['count']:>8,}  {entry['id']} ({entry['verdict']})")
    for item in failures:
        print(f"  {item['what']}: {item['engine']} on {item['file']}: {cut(item['error'], 200)}")
    for name in stale:
        print(f"  stale: {name} in differences.toml matched nothing")
