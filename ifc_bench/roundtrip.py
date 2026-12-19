"""`bench roundtrip`: open a model, save it unchanged, and read both files with another engine.

The reader never belongs to the engine that saved the file: files from IfcOpenShell are read
with slopifc and everything else with `--reader`. Schema, entity count, entities per type and
every attribute are compared by ExpressID. An engine may number entities as it likes; when the
ID sets differ the file is reported as renumbered, and only the types and the products (by
GlobalId, with type and Name) are compared. Reals are equal within 1e-12 relative.
The rows don't say which lists are sets, so a set written in another order counts as changed.

results/roundtrip.json, besides the common fields of run.write_result:

    {"models": 64,
     "engines": {"<engine>": {
         "reader": "ifcopenshell",
         "preserved": 60,               # nothing changed, IDs included
         "renumbered": ["corpus/model.ifc"],   # new IDs, types and products unchanged
         "changed": [{"model": "...", "renumbered": false, "total": 12,
                      "differences": ["#5 IFCWALL[3]: [\\"s\\", \\"a\\"] -> null"]}],   # the first 10
         "errors": [{"model": "...", "step": "save", "error": "..."}],
         "unreadable": [{"model": "...", "error": "...", "save_error": null}]}}}

An error's step is `save`, or `read` when the reader can't open the saved file. `unreadable`
holds models whose original the reader can't open, so nothing can be compared; `save_error`
says whether the engine refused the file as well. A crash or timeout while saving is always an
error. `complete` is false when the run was narrowed, and `failed` true when the exit code is 1.
The STEP header is not compared.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import corpus, engines, run, source

TMP = source.CACHE / "tmp"
READERS = ("ifcopenshell", "slopifc-python")
SHOWN = 10
CORPORA = "buildingsmart-samples,web-ifc-fixtures"


def add_arguments(parser):
    parser.add_argument("--engines", help="comma-separated; default: all that can save")
    parser.add_argument("--reader", default=READERS[0], help="engine that reads the files back (default: %(default)s)")
    parser.add_argument("--corpus", default=CORPORA, help="comma-separated (default: %(default)s)")
    parser.add_argument("--match", help="only models whose path contains this text")
    parser.add_argument("--max-mb", type=float, help="skip larger models")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--timeout", type=float, default=600, help="seconds per adapter call")


def related(a: engines.Engine, b: engines.Engine) -> bool:
    """The same engine, or two bindings of slopifc."""
    return a.name == b.name or bool(a.binding and b.binding)


def reader_for(writer: engines.Engine, wanted: engines.Engine) -> engines.Engine:
    if not related(writer, wanted):
        return wanted
    return next(engines.ENGINES[name] for name in READERS if not related(writer, engines.ENGINES[name]))


def same(a, b) -> bool:
    """Equality of two values in the encoding of docs/protocol.md."""
    if a == b:
        return True
    if not (isinstance(a, list) and isinstance(b, list)) or len(a) != len(b):
        return False
    if a[:1] == b[:1] == ["r"]:
        return math.isclose(float(a[1]), float(b[1]), rel_tol=1e-12)
    return all(same(x, y) for x, y in zip(a, b))


def compare(before: dict, after: dict) -> tuple[bool, list[str]]:
    """Two `data --rows` results -> (renumbered, every difference)."""
    found = [f"{key}: {before[key]} -> {after[key]}" for key in ("schema", "count") if before[key] != after[key]]
    for name in sorted(before["types"].keys() | after["types"].keys()):
        old, new = before["types"].get(name, 0), after["types"].get(name, 0)
        if old != new:
            found.append(f"{name}: {old} -> {new} entities")
    if before["rows"].keys() != after["rows"].keys():
        old, new = (Counter(tuple(p[1:]) for p in side["products"]) for side in (before, after))
        found += [f"product lost: {json.dumps(p, ensure_ascii=False)}" for p in (old - new).elements()]
        found += [f"product added: {json.dumps(p, ensure_ascii=False)}" for p in (new - old).elements()]
        return True, found
    for key, (name, values) in before["rows"].items():
        new_name, new_values = after["rows"][key]
        if name != new_name or len(values) != len(new_values):
            found.append(f"#{key}: {name} with {len(values)} attributes -> {new_name} with {len(new_values)}")
            continue
        for index, (old, new) in enumerate(zip(values, new_values)):
            if not same(old, new):
                found.append(f"#{key} {name}[{index}]: {shorten(old)} -> {shorten(new)}")
    return False, found


def shorten(value) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 100 else text[:97] + "..."


def check(build, model: corpus.Model, pairs, folder: Path, timeout: float) -> dict[str, tuple[str, dict]]:
    """Save one model with every writer -> engine: (bucket of the result, its entry)."""
    name = f"{model.corpus}/{model.name}"
    originals, found = {}, {}
    for writer, reader in pairs:
        if reader.name not in originals:
            originals[reader.name] = run.call(reader, build, "data", model.path, "--rows", timeout=timeout)
        before = originals[reader.name]
        with tempfile.TemporaryDirectory(dir=folder) as scratch:
            out = Path(scratch) / "saved.ifc"
            saved = run.call(writer, build, "save", model.path, "--out", run.long_path(out), timeout=timeout)
            if not before["ok"] and not (saved.get("crash") or saved.get("timeout")):
                found[writer.name] = "unreadable", {"model": name, "error": before["error"], "save_error": saved.get("error")}
                continue
            if not saved["ok"]:
                found[writer.name] = "errors", {"model": name, "step": "save", "error": saved["error"]}
                continue
            after = run.call(reader, build, "data", out, "--rows", timeout=timeout)
        if not after["ok"]:
            found[writer.name] = "errors", {"model": name, "step": "read", "error": after["error"]}
            continue
        renumbered, differences = compare(before, after)
        if differences:
            found[writer.name] = "changed", {"model": name, "renumbered": renumbered, "total": len(differences), "differences": differences[:SHOWN]}
        else:
            found[writer.name] = ("renumbered" if renumbered else "preserved"), {"model": name}
    return found


def summarize(pairs, checked: list[dict[str, tuple[str, dict]]]) -> dict:
    table = {}
    for writer, reader in pairs:
        entry = {"reader": reader.name, "preserved": 0, "renumbered": [], "changed": [], "errors": [], "unreadable": []}
        for found in checked:
            bucket, item = found[writer.name]
            if bucket == "preserved":
                entry["preserved"] += 1
            else:
                entry[bucket].append(item["model"] if bucket == "renumbered" else item)
        table[writer.name] = entry
    return {"models": len(checked), "engines": table}


def fails(entry: dict, models: int) -> bool:
    """For slopifc, which keeps every ID. With new IDs only types and products can be compared, so lost data could pass."""
    return bool(entry["renumbered"] or entry["changed"] or entry["errors"] or len(entry["unreadable"]) == models)


def main(args, path):
    wanted = engines.select(args.reader, "rows")[0]
    pairs = [(writer, reader_for(writer, wanted)) for writer in engines.select(args.engines, "save")]
    models = corpus.models(args.corpus, args.match, args.max_mb)
    build = source.build(path, tuple({e.binding for pair in pairs for e in pair if e.binding}))
    TMP.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=TMP, prefix="roundtrip-") as folder, ThreadPoolExecutor(args.jobs) as pool:
        checked = list(pool.map(lambda model: check(build, model, pairs, Path(folder), args.timeout), models))
    body = summarize(pairs, checked)

    for name, entry in body["engines"].items():
        print(f"{name} (read with {entry['reader']}): {entry['preserved']} of {body['models']} preserved, "
              f"{len(entry['renumbered'])} renumbered, {len(entry['changed'])} changed, {len(entry['errors'])} errors, "
              f"{len(entry['unreadable'])} not comparable")
        for item in entry["changed"]:
            print(f"  changed  {item['model']}: {item['total']} differences, first: {item['differences'][0]}")
        for item in entry["errors"]:
            print(f"  error    {item['model']} ({item['step']}): {item['error'][:200]}")
        for item in entry["unreadable"]:
            print(f"  skipped  {item['model']}: the reader can't open it: {item['error'][:120]}")
    body["complete"] = not (args.engines or args.match or args.max_mb) and args.corpus == CORPORA
    body["failed"] = any(fails(body["engines"][w.name], body["models"]) for w, _ in pairs if w.binding)
    run.write_result("roundtrip", build, body)
    return int(body["failed"])
