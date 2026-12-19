"""`bench report`: results/report.html, one page from the latest result of every command.

Engines are always listed in the order of engines.py and never sorted by a result.
"""
from __future__ import annotations

import json
from html import escape
from pathlib import Path

from .engines import ENGINES
from .run import RESULTS

SHOWN = 12  # unexplained groups listed per section; the JSON has all of them

PAGE = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ifc-bench results</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fragment+Mono&family=Host+Grotesk:wght@400;600;800&display=swap">
<style>
:root { --paper: #fff; --ink: #111; --quiet: #666; --line: #d8d8d8; --fill: #f3f3f3; }
@media (prefers-color-scheme: dark) { :root { --paper: #141414; --ink: #eee; --quiet: #999; --line: #363636; --fill: #202020; } }
* { box-sizing: border-box; }
body { margin: 0 auto; max-width: 1080px; padding: 40px 24px 96px; background: var(--paper); color: var(--ink); font: 16px/1.5 "Host Grotesk", system-ui, sans-serif; }
h1 { font-size: 44px; line-height: 1; font-weight: 800; letter-spacing: -0.03em; margin: 0 0 16px; }
h2 { font-size: 26px; font-weight: 800; letter-spacing: -0.02em; margin: 72px 0 4px; padding-top: 12px; border-top: 3px solid var(--ink); }
h3 { font-size: 16px; font-weight: 600; margin: 32px 0 8px; }
p { max-width: 68ch; margin: 0 0 12px; }
.meta, .note { color: var(--quiet); font-size: 14px; }
.scroll { overflow-x: auto; margin-bottom: 12px; }
summary { cursor: pointer; }
td.long { font-family: "Fragment Mono", ui-monospace, monospace; font-size: 13px; overflow-wrap: anywhere; min-width: 220px; }
table { border-collapse: collapse; width: 100%; font-size: 14px; }
th { text-align: left; font-weight: 600; border-bottom: 1px solid var(--ink); padding: 6px 16px 6px 0; vertical-align: bottom; }
td { border-bottom: 1px solid var(--line); padding: 6px 16px 6px 0; vertical-align: top; }
td.name, td.n, code { font-family: "Fragment Mono", ui-monospace, monospace; font-size: 13px; }
td.name { white-space: nowrap; }
td.n, th.n { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
td.bar { width: 30%; min-width: 140px; }
.bar i { display: block; height: 10px; margin-top: 6px; background: var(--ink); min-width: 1px; }
.warn { border: 2px solid var(--ink); padding: 10px 14px; margin: 12px 0; }
code { overflow-wrap: anywhere; }
</style>
<body>
"""


def number(value) -> str:
    return f"{value:,}"


def table(columns: list[str], rows: list[list[str]]) -> str:
    """Column names starting with `>` hold numbers, `@` names, `~` long file names, `|` bars drawn from a share of 0 to 1."""
    if not rows:
        return ""
    kinds = [{">": "n", "@": "name", "~": "long", "|": "bar"}.get(name[:1], "") for name in columns]
    head = "".join(f'<th class="{"n" if kind == "n" else ""}">{escape(name.lstrip(">@~|"))}</th>' for name, kind in zip(columns, kinds))
    body = []
    for row in rows:
        cells = []
        for cell, kind in zip(row, kinds):
            content = f'<i style="width:{100 * cell:.2f}%"></i>' if kind == "bar" else escape(str(cell))
            cells.append(f'<td class="{kind}">{content}</td>')
        body.append(f"<tr>{''.join(cells)}</tr>")
    return f'<div class="scroll"><table><tr>{head}</tr>{"".join(body)}</table></div>\n'


def stamp(result: dict) -> str:
    slopifc = result["slopifc"]
    dirty = " with uncommitted changes" if slopifc["dirty"] else ""
    check = "fails" if result["failed"] else "passes"
    partial = "" if result["complete"] else " Partial run: not every file and engine was included."
    return f'<p class="meta">slopifc <code>{slopifc["commit"][:9]}</code>{dirty}, {result["created"][:16].replace("T", " ")} UTC. <b>slopifc {check} this check.</b>{partial}</p>\n'


def ordered(names) -> list[str]:
    known = list(ENGINES)
    return sorted(names, key=lambda n: known.index(n) if n in known else len(known))


def explanations(result: dict) -> str:
    rows = [[number(e["count"]), e["verdict"], e["reason"]] for e in sorted(result["explanations"], key=lambda e: -e["count"]) if e["count"]]
    return "<h3>Reviewed differences</h3>\n" + table([">count", "verdict", "reason"], rows) if rows else ""


def count(amount: int, noun: str) -> str:
    return f"{amount:,} {noun}{'' if amount == 1 else 's'}"


def rejected(result: dict) -> str:
    rows = [[", ".join(e["engines"]), example(e["file"]), " ".join(e["error"].split())[:110]] for e in result["errors"] if not e["explained"]]
    return "<h3>Files an engine could not read or place</h3>\n" + table(["@engine", "~file", "reason"], rows) if rows else ""


def failures(result: dict) -> str:
    rows = [[f["what"], f["engine"], example(f["file"]), " ".join(f["error"].split())[:90]] for f in result["failures"]]
    return "<h3>Crashes and timeouts</h3>\n" + table(["kind", "@engine", "~file", "error"], rows) if rows else ""


def example(text: str) -> str:
    return Path(text).name


def data(result: dict) -> str:
    rows = []
    for name in ordered(result["totals"]):
        total = result["totals"][name]
        rows.append([name, number(total["files"]), number(total["alone"]), number(total["values"]) if total["values"] else "not offered",
                     number(total["differences"]), number(total["unexplained"])])
    open_groups = [g for g in result["groups"] if not g["explained"]]
    groups = [[number(g["count"]), g["kind"], " / ".join(g["engines"]), g["entity"] or "various", example(g["examples"][0]["file"])] for g in open_groups[:SHOWN]]
    more = f'<p class="note">{len(open_groups) - SHOWN} more groups are in data.json.</p>' if len(open_groups) > SHOWN else ""
    return (f"<p>Schema, entities and attribute values in {number(result['files'])} files, compared with {escape(result['reference'])}. "
            "A difference does not say which side is right.</p>\n"
            + table(["@engine", ">files", ">only it opened", ">values compared", ">differences", ">not yet explained"], rows)
            + explanations(result) + failures(result)
            + ("<h3>Not yet explained</h3>\n" + table([">count", "kind", "@engines", "@entity", "~for example"], groups) + more if groups else ""))


def geometry(result: dict) -> str:
    votes, total = result["votes"], sum(result["votes"].values()) or 1
    labels = {"agree": "every engine agrees", "majority": "most engines agree", "no majority": "no majority", "too few engines": "two engines, which differ"}
    rows = [[labels[name], number(votes[name]), f"{votes[name] / total:.1%}", votes[name] / total] for name in labels if votes.get(name)]
    alone = {engine: {"missing": 0, "differs": 0, "extra": 0} for engine in result["engines"]}
    for group in result["groups"]:
        if group["kind"] in ("missing", "differs", "extra"):
            for engine in group["engines"]:
                alone[engine][group["kind"]] += group["count"]
    silent = sum(g["count"] for g in result["groups"] if g["missed"] and g["report"] == "silent")
    bindings = result["bindings"]
    apart = {name: {mode: 0 for mode in bindings["modes"]} for name in bindings["engines"]}
    for group in bindings["groups"]:
        if not group["explained"]:
            apart[group["engines"][1]][group["mode"]] += group["count"]
    modes = {"default": "as placed", "origin": "moved near the origin"}
    return (f"<p>One vote per engine on every product in {number(result['files'])} files. A product matches when its bounding box and volume do. "
            "The majority is evidence, not proof.</p>\n"
            + table(["result", ">products", ">share", "|"], rows)
            + "<h3>Which engine leaves the majority</h3>\n"
            + table(["@engine", ">no shape", ">another shape", ">shape others lack"],
                    [[name, *(number(alone[name][kind]) for kind in ("missing", "differs", "extra"))] for name in ordered(alone)])
            + f"<p>slopifc left out {count(silent, 'product')} that the others draw, without reporting them as incomplete. "
            f"{count(len(result['not_compared']), 'file')} had fewer than two answers and could not be compared.</p>\n"
            + "<h3>slopifc bindings against each other</h3>\n"
            + f"<p>Unexplained differences from {escape(bindings['reference'])} in presence, triangles, bounds or volume. One product can have several.</p>\n"
            + table(["@binding", *(f">{modes[mode]}" for mode in bindings["modes"])], [[name, *map(number, apart[name].values())] for name in ordered(apart)])
            + rejected(result) + explanations(result) + failures(result))


def ids(result: dict) -> str:
    cases = result["cases"]
    rows = []
    for name in ordered(result["engines"]):
        entry = result["engines"][name]
        rows.append([name, number(entry["correct"]), number(len(entry["wrong"])), number(len(entry["errors"])), entry["correct"] / cases])
    wrong: dict[str, dict] = {}
    for name in ordered(result["engines"]):
        for item in result["engines"][name]["wrong"]:
            wrong.setdefault(item["case"], {"expected": item["expected"], "engines": []})["engines"].append(f"{name}: {item['got']}")
    details = [[case, entry["expected"], ", ".join(entry["engines"])] for case, entry in sorted(wrong.items())]
    return (f"<p>{number(cases)} official test cases. The expected verdict comes from the test suite, not from another engine.</p>\n"
            + table(["@engine", ">correct", ">wrong", ">errors", "|"], rows)
            + (f"<details><summary>{len(details)} cases that at least one engine gets wrong</summary>\n"
               + table(["~case", "expected", "got"], details) + "</details>\n" if details else ""))


def roundtrip(result: dict) -> str:
    rows = [[name, entry["reader"], *(number(n) for n in (entry["preserved"], len(entry["renumbered"]), len(entry["changed"]), len(entry["errors"]), len(entry["unreadable"])))]
            for name, entry in ((name, result["engines"][name]) for name in ordered(result["engines"]))]
    return (f"<p>{number(result['models'])} models saved unchanged, then compared with the original by an engine that did not write them.</p>\n"
            + table(["@saved by", "@read by", ">unchanged", ">new numbers only", ">changed", ">errors", ">can't compare"], rows))


def speed(result: dict) -> str:
    parts = [f"<p>Median of {count(result['settings']['repeat'], 'run')} per row, each in a new process and starting from the file. Engines are listed in a fixed order, not by speed. Peak memory includes the runtime of the language.</p>\n"]
    if result["load"]["busy"]:
        parts.append(f'<p class="warn">The machine was busy ({result["load"]["cpu_percent"]:.0f}% CPU) when this ran. These times are not reliable.</p>\n')
    for model in result["models"]:
        parts.append(f"<h3>{escape(example(model['name']))}, {model['bytes'] / 1e6:.1f} MB</h3>\n")
        rows = []
        for row in model["rows"]:
            label = row["engine"] + (f", {count(row['threads'], 'thread')}" if row["threads"] else "")
            if row["comparable"]:
                peak = (row["memory"] or {}).get("peak_bytes")
                rows.append([row["what"], label, f"{row['ms']['median']:,.1f}", f"{row['ms']['min']:,.1f} to {row['ms']['max']:,.1f}",
                             number(row["items"]), f"{peak / 1e6:,.0f}" if peak else "unknown"])
            else:
                rows.append([row["what"], label, "not comparable", " ".join(row["reason"].split())[:90], "", ""])
        parts.append(table(["operation", "@engine", ">median ms", ">range", ">items", ">peak MB"], rows))
        for what, same in model["same_items"].items():
            if not same:
                parts.append(f'<p class="note">The engines returned different numbers of items for {what}, so those times cover different work.</p>\n')
    return "".join(parts)


SECTIONS = {"data": ("Data", data), "geometry": ("Geometry", geometry), "ids": ("IDS", ids),
            "roundtrip": ("Save and reopen", roundtrip), "speed": ("Speed and memory", speed)}


def render(results: dict[str, dict]) -> str:
    commits = {r["slopifc"]["tree"] for r in results.values()}
    parts = [PAGE, "<h1>ifc-bench</h1>\n"]
    if len(commits) > 1:
        parts.append('<p class="warn">These results come from different versions of slopifc.</p>\n')
    for name, (title, section) in SECTIONS.items():
        parts.append(f"<h2>{title}</h2>\n")
        parts.append(stamp(results[name]) + section(results[name]) if name in results
                     else f'<p class="note">No result yet. Run <code>uv run bench {name}</code>.</p>\n')
    return "".join(parts) + "</body>\n</html>\n"


def main() -> int:
    results = {name: json.loads((RESULTS / f"{name}.json").read_text(encoding="utf-8")) for name in SECTIONS if (RESULTS / f"{name}.json").is_file()}
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / "report.html"
    path.write_text(render(results), encoding="utf-8")
    print(f"wrote {path}")
    return 0
