"""`bench publish`: one small file for the results site, site/src/data/runs/<date>-<commit>.json.

Only a complete run of every command on one committed slopifc can be published. The file is
public, so it is built field by field: error texts stay out because they contain local paths.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import corpus
from .engines import ENGINES
from .run import RESULTS, ROOT

RUNS = ROOT / "site/src/data/runs"
COMMANDS = ("data", "geometry", "ids", "roundtrip", "speed")


def problems(results: dict[str, dict]) -> list[str]:
    """Why these results can't be published; empty when they can."""
    found = [f"no result for {name}: run `bench {name}`" for name in COMMANDS if name not in results]
    for name, result in results.items():
        if not result["complete"]:
            found.append(f"{name} is a partial run")
        if result["slopifc"]["dirty"]:
            found.append(f"{name} ran on uncommitted changes to slopifc")
        if "versions" not in result:
            found.append(f"{name} doesn't record the engine versions: run it again")
    if len({result["slopifc"]["tree"] for result in results.values()}) > 1:
        found.append("the results come from different versions of slopifc")
    if len({json.dumps(result.get("versions"), sort_keys=True) for result in results.values()}) > 1:
        found.append("the results come from different versions of the other engines")
    if "speed" in results and results["speed"]["load"]["busy"]:
        found.append("the machine was busy during the speed run")
    return found


def data(result: dict) -> dict:
    return {
        "files": result["files"], "reference": result["reference"],
        "engines": {name: {"values": total["values"], "unexplained": total["unexplained"]} for name, total in result["totals"].items()},
        # Files that one slopifc binding opens and another refuses.
        "refused": [{"by": group["engines"][1], "opened_by": group["engines"][0], "files": group["files"]}
                    for group in result["groups"] if group["kind"] == "open" and group["fails"]],
        "explanations": explanations(result),
    }


def geometry(result: dict) -> dict:
    return {"files": result["files"], "votes": result["votes"], "engines": apart(result), "explanations": explanations(result)}


def apart(result: dict) -> dict[str, dict[str, int]]:
    """Products for which an engine leaves the majority. `reported`: missing ones slopifc itself lists as incomplete."""
    found = {engine: {"missing": 0, "reported": 0, "differs": 0, "extra": 0} for engine in result["engines"]}
    for group in result["groups"]:
        if group["kind"] in ("missing", "differs", "extra"):
            for engine in group["engines"]:
                found[engine][group["kind"]] += group["count"]
                if group["kind"] == "missing" and group["report"] == "flagged":
                    found[engine]["reported"] += group["count"]
    return found


def explanations(result: dict) -> list[dict]:
    return [{key: entry[key] for key in ("count", "verdict", "reason")} for entry in result["explanations"] if entry["count"]]


def ids(result: dict) -> dict:
    return {"cases": result["cases"], "engines": {name: entry["correct"] for name, entry in result["engines"].items()}}


def roundtrip(result: dict) -> dict:
    return {"models": result["models"], "engines": {
        name: {"reader": entry["reader"], "preserved": entry["preserved"], "changed": len(entry["renumbered"]) + len(entry["changed"]),
               "failed": len(entry["errors"]), "unreadable": len(entry["unreadable"])}
        for name, entry in result["engines"].items()}}


def speed(result: dict) -> dict:
    return {"repeat": result["settings"]["repeat"], "models": [
        {"name": Path(model["name"]).stem, "bytes": model["bytes"], "rows": [timing(row) for row in model["rows"]]}
        for model in result["models"]]}


def timing(row: dict) -> dict:
    peak = (row["memory"] or {}).get("peak_bytes")
    last = row["samples"][-1] if row["samples"] else {}
    why = None if row["comparable"] else "crashed" if last.get("crash") else "timed out" if last.get("timeout") else "failed"
    return {"engine": row["engine"], "what": row["what"], "threads": row["threads"], "items": row["items"],
            "ms": row["ms"] and [round(row["ms"][key], 2) for key in ("median", "min", "max")],
            "peak_mb": peak and round(peak / 1e6), "why": why}


def summary(results: dict[str, dict]) -> dict:
    newest = max(results.values(), key=lambda result: result["created"])
    slopifc = newest["slopifc"]
    versions = newest["versions"]
    return {
        "created": newest["created"],
        "slopifc": {key: slopifc[key] for key in ("version", "commit", "committed")},
        "machine": newest["machine"],
        "engines": [{"name": engine.name, "label": engine.label, "language": engine.language, "slopifc": engine.binding is not None,
                     "version": slopifc["version"] if engine.binding else versions.get(engine.name)} for engine in ENGINES.values()],
        "corpora": [{"name": c.name, "repo": c.repo, "commit": c.commit, "licence": c.licence, "about": c.about} for c in corpus.load().values()],
        "data": data(results["data"]), "geometry": geometry(results["geometry"]), "ids": ids(results["ids"]),
        "roundtrip": roundtrip(results["roundtrip"]), "speed": speed(results["speed"]),
    }


def main() -> int:
    results = {name: json.loads((RESULTS / f"{name}.json").read_text(encoding="utf-8")) for name in COMMANDS if (RESULTS / f"{name}.json").is_file()}
    if found := problems(results):
        raise SystemExit("can't publish:\n  " + "\n  ".join(found))
    run = summary(results)
    path = RUNS / f"{run['created'][:10]}-{run['slopifc']['commit'][:7]}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {path.relative_to(ROOT)}; commit it to put it on the site")
    return 0
