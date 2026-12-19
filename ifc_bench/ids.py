"""`bench ids`: every engine's IDS verdicts against the buildingSMART test cases.

The expected verdict is the start of the file name, as defined in the corpus's own
TestCases/scripts.md, never the answer of another engine:

- pass:    all requirements are satisfied
- fail:    at least one requirement fails
- invalid: the IDS doesn't comply with the Audit tool and no model could satisfy it.
           The documented result is also "at least one requirement fails", so an engine
           is right when it reports a failure or when it rejects the IDS.

A specification written for another IFC version still counts: the corpus has a case named
"specification version is purely metadata and does not impact pass or fail result", and nine
more pairs where the versions differ. An engine that skips such a specification gives no
verdict, which is wrong here.

results/ids.json, besides the common fields of run.write_result:

    {"cases": 334,
     "expected": {"pass": 187, "fail": 120, "invalid": 27},
     "engines": {"<engine>": {
         "correct": 330,
         "rejected": 3,                  # of the correct ones: invalid cases it refused to run
         "wrong": [{"case": "ids/fail-x.ids", "expected": "fail", "got": "pass"}],
         "errors": [{"case": "...", "expected": "pass", "error": "..."}]}},
     "disagreements": [{"case": "...", "expected": "fail", "got": {"<engine>": "pass"}}]}

`got` is pass, fail, rejected, skipped (every specification was skipped), undecided (the
engine reported something else, such as a pattern it can't evaluate) or, in disagreements
only, error. Disagreements list every engine's answer.
"""
from __future__ import annotations

import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from . import corpus, engines, run, source

ACCEPTED = {"pass": {"pass"}, "fail": {"fail"}, "invalid": {"fail", "rejected"}}


def add_arguments(parser):
    parser.add_argument("--engines", help="comma-separated; default: all that support ids")
    parser.add_argument("--match", help="only cases whose path contains this text")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    parser.add_argument("--timeout", type=float, default=120, help="seconds per case")


def outcome(result: dict) -> str:
    if not result["ok"]:
        return "rejected" if result.get("invalid") else "error"
    verdicts = set(result["specifications"])
    if "fail" in verdicts:
        return "fail"
    if verdicts - {"pass", "skipped"}:
        return "undecided"
    return "pass" if "pass" in verdicts else "skipped"


def score(expected: dict[str, str], results: dict[str, dict[str, dict]]) -> dict:
    """`expected`: case -> pass, fail or invalid. `results`: engine -> case -> adapter result."""
    table = {}
    for engine, answers in results.items():
        entry = {"correct": 0, "rejected": 0, "wrong": [], "errors": []}
        for case, want in expected.items():
            got = outcome(answers[case])
            if got == "error":
                entry["errors"].append({"case": case, "expected": want, "error": answers[case]["error"]})
            elif got in ACCEPTED[want]:
                entry["correct"] += 1
                entry["rejected"] += got == "rejected"
            else:
                entry["wrong"].append({"case": case, "expected": want, "got": got})
        table[engine] = entry
    disagreements = []
    for case, want in expected.items():
        got = {engine: outcome(answers[case]) for engine, answers in results.items()}
        if len(set(got.values())) > 1:
            disagreements.append({"case": case, "expected": want, "got": got})
    return {"cases": len(expected), "expected": dict(Counter(expected.values())), "engines": table, "disagreements": disagreements}


def main(args, path):
    chosen = engines.select(args.engines, "ids")
    files = {"/".join(m.name.split("/")[-2:]): m.path for m in corpus.models("buildingsmart-ids", args.match, suffix=".ids")}
    expected = {case: case.split("/")[-1].split("-")[0] for case in files}
    if odd := [case for case, want in expected.items() if want not in ACCEPTED]:
        raise SystemExit(f"no expected verdict in the file name: {', '.join(odd)}")
    build = source.build(path, tuple({e.binding for e in chosen if e.binding}))

    def check(job):
        engine, case = job
        return run.call(engine, build, "ids", files[case].with_suffix(".ifc"), "--ids", run.long_path(files[case]), timeout=args.timeout)

    jobs = [(engine, case) for engine in chosen for case in files]
    results = {engine.name: {} for engine in chosen}
    with ThreadPoolExecutor(args.jobs) as pool:
        for (engine, case), result in zip(jobs, pool.map(check, jobs)):
            results[engine.name][case] = result
    body = score(expected, results)

    for name, entry in body["engines"].items():
        print(f"{name}: {entry['correct']} of {body['cases']} correct, {len(entry['wrong'])} wrong, {len(entry['errors'])} errors")
        for item in entry["wrong"]:
            print(f"  wrong  {item['case']}: {item['got']}")
        for item in entry["errors"]:
            print(f"  error  {item['case']}: {item['error'][:200]}")
    if len(chosen) > 1:
        print(f"the engines disagree on {len(body['disagreements'])} cases")
    run.write_result("ids", build, body)
    return int(any(body["engines"][e.name]["wrong"] or body["engines"][e.name]["errors"] for e in chosen if e.binding))
