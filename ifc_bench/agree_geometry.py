"""`bench geometry`: a majority vote between engines on the shape of every product.

All slopifc bindings together have one vote, given by `--binding`. A second section
compares the bindings with each other, exactly, with and without `--origin`.

results/geometry.json, besides the fields run.write_result adds:

    engines              the voters, slopifc first
    complete             true when nothing was filtered, so `stale` can be trusted
    files                number of files
    votes                {verdict: products}, over the files where at least two voters answered
      agree              every voter has the product and the shapes match
      differs, missing   the majority has a shape; one engine has another one, or none
      extra              only a minority has the product
      no majority        three or more voters, no shape has most votes
      too few engines    two voters that differ
    silent_misses        groups of products slopifc left out without saying so; same shape as
                         `groups`, which starts with them too
    groups               disagreements that belong together, worst first:
      fails              unexplained, and slopifc is alone with its result or left the product out silently
      explained          id of the entry in differences.toml, or null
      kind               a verdict, as above
      engines            the engine that stands alone; all voters for the last two verdicts
      entity             type in capitals
      missed             true when slopifc is the one, or one of those, that left the product out
      report             set when slopifc missed it or stands alone: "flagged" (slopifc itself reported
                         the product as incomplete), "silent" (it did not), or "list truncated" (its
                         list was cut short, so this can't be known)
      count, files       how many products, in how many files
      examples           [{file, id, shapes: {engine: {triangles, volume, min, max} or null}}]
    bindings             {reference, engines, modes: {default|origin: {files, products}}, groups};
                         groups have kind "binding", the engines [reference, other], and
      what               open | missing | extra | triangles | bounds | volume
      mode               default | origin
      cause              "single precision": bounds or volume differ by no more than two steps of a
                         32-bit float; "flagged": a binding reported the product as incomplete; or null
      examples           [{file, id, entity, reference, other}]
    origin_needed        files where slopifc returned nothing at all until it was asked to rebase
                         the model near the origin; that second result was used for the vote
    not_compared         [{file, errors: {engine: text}}], files with fewer than two answers
    errors               [{kind: "open", engines: [engine], file, error, explained, fails}], an engine
                         rejected a file that another one read; slopifc fails unless most rejected it
    explanations, failures, stale, failed    as in agree_data.py
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from itertools import combinations

from . import engines, run
from .agree import Groups, Reviewed, add_arguments as common_arguments, build, cut, each_file, failed_hard, failure, is_full, is_slopifc, print_ending

# Engines approximate curves with different numbers of segments, which moves the bounds
# of a round product by up to about 2% of its size. 5 mm covers the smallest products.
BOUNDS_METRES = 0.005
BOUNDS_RELATIVE = 0.02
# The same approximation makes a coarse cylinder a few percent lighter than a fine one.
VOLUME_RELATIVE = 0.03
# Bindings read the same triangles, so only the last digits of the adapters' own sums may
# differ: a micrometre, and for the volume a micrometre over the whole surface of its box.
BINDING_METRES = 1e-6

# Some engines draw these and others leave them out on purpose.
IGNORED = {"IFCOPENINGELEMENT", "IFCOPENINGSTANDARDCASE", "IFCSPACE", "IFCANNOTATION", "IFCGRID", "IFCSITE", "IFCSPATIALZONE"}


def add_arguments(parser) -> None:
    common_arguments(parser)
    parser.add_argument("--binding", default="slopifc-python", help="slopifc binding that votes (default: slopifc-python, or the first one selected)")


# --- comparison -------------------------------------------------------------------------------

def size(shape: dict) -> list[float]:
    return [high - low for low, high in zip(shape["min"], shape["max"])]


def bounds_apart(a: dict, b: dict) -> float:
    return max(abs(x - y) for side in ("min", "max") for x, y in zip(a[side], b[side]))


def same_shape(a: dict, b: dict) -> bool:
    """The match rule between engines. The sign of a volume only depends on the winding."""
    tolerance = max(BOUNDS_METRES, BOUNDS_RELATIVE * max(*size(a), *size(b)))
    va, vb = abs(a["volume"]), abs(b["volume"])
    return bounds_apart(a, b) <= tolerance and abs(va - vb) <= VOLUME_RELATIVE * max(va, vb)


def vote(products: dict[str, dict]) -> Iterator[dict]:
    """One verdict per product, or one per engine that stands alone. `products`: {engine: {id: shape}}."""
    voters = list(products)
    for i in sorted({i for shapes in products.values() for i in shapes}, key=int):
        shapes = {e: products[e].get(i) for e in voters}
        present = [e for e in voters if shapes[e]]
        types = [shapes[e]["type"] for e in present]
        if IGNORED.intersection(types):
            continue
        base = {"id": int(i), "entity": types[0], "shapes": shapes}
        absent = [e for e in voters if not shapes[e]]
        agreeing = max(_matching(present, shapes), absent, key=len)
        if len(agreeing) == len(voters):
            yield {**base, "kind": "agree", "engines": tuple(voters)}
        elif len(voters) < 3:
            yield {**base, "kind": "too few engines", "engines": tuple(voters)}
        elif len(agreeing) * 2 <= len(voters):
            yield {**base, "kind": "no majority", "engines": tuple(voters)}
        else:
            for engine in voters:
                if engine not in agreeing:
                    kind = "missing" if not shapes[engine] else "extra" if agreeing is absent else "differs"
                    yield {**base, "kind": kind, "engines": (engine,)}


def _matching(present: list[str], shapes: dict[str, dict]) -> list[str]:
    """The largest set of engines whose shapes all match each other."""
    for count in range(len(present), 0, -1):
        for chosen in combinations(present, count):
            if all(same_shape(shapes[a], shapes[b]) for a, b in combinations(chosen, 2)):
                return list(chosen)
    return []


def judge_slopifc(verdict: dict, slopifc: str, flagged: list[int] | None, truncated: bool) -> dict:
    """Whether slopifc left out a product it should have, and whether it reported its missing or lonely shape."""
    missed = slopifc in verdict["engines"] and not verdict["shapes"][slopifc]
    if not missed and verdict["engines"] != (slopifc,):
        return {"missed": False, "report": None}
    return {"missed": missed, "report": "flagged" if verdict["id"] in (flagged or ()) else "list truncated" if truncated else "silent"}


def fails(verdict: dict) -> bool:
    alone = len(verdict["engines"]) == 1 and is_slopifc(verdict["engines"][0])
    return not verdict["explained"] and (alone or verdict["missed"] and verdict["report"] == "silent")


def compare_bindings(reference: dict, other: dict) -> Iterator[dict]:
    """Everything that isn't the same in two bindings' results of one file, at most one per product and kind."""
    if not reference["ok"] or not other["ok"]:
        if reference["ok"] != other["ok"]:
            said = ["opened" if r["ok"] else cut(r["error"]) for r in (reference, other)]
            yield {"what": "open", "id": None, "entity": None, "cause": None, "reference": said[0], "other": said[1]}
        return
    ours, theirs = reference["products"], other["products"]
    flagged = {*(reference["flagged"] or ()), *(other["flagged"] or ())}
    for i in sorted(ours.keys() | theirs.keys(), key=int):
        a, b = ours.get(i), theirs.get(i)
        def found(what: str, x, y, rounding: bool = False) -> dict:
            cause = "single precision" if rounding else "flagged" if int(i) in flagged else None
            return {"what": what, "id": int(i), "entity": (a or b)["type"], "cause": cause, "reference": x, "other": y}
        if not a or not b:
            yield found("extra" if b else "missing", bool(a), bool(b))
            continue
        x, y, z = size(a)
        surface, apart, heavier = 2 * (x * y + y * z + z * x), bounds_apart(a, b), abs(a["volume"] - b["volume"])
        # Two steps of a 32-bit float at this distance from the origin.
        step = 2 * 2 ** -23 * max(abs(v) for side in ("min", "max") for v in a[side])
        if a["triangles"] != b["triangles"]:
            yield found("triangles", a["triangles"], b["triangles"])
        if apart > BINDING_METRES:
            yield found("bounds", [a["min"], a["max"]], [b["min"], b["max"]], apart <= step)
        if heavier > BINDING_METRES * surface + BINDING_METRES ** 3:
            yield found("volume", a["volume"], b["volume"], heavier <= step * surface)


# --- command ----------------------------------------------------------------------------------

def main(args, path) -> int:
    chosen = engines.select(args.engines, "geometry")
    bindings = [e for e in chosen if e.binding]
    bindings.sort(key=lambda e: e.name != args.binding)  # stable: the voting binding first
    voters = [*bindings[:1], *(e for e in chosen if not e.binding)]
    built = build(path, chosen)
    reviewed = Reviewed.load("geometry")
    groups = Groups(reviewed, ("explained", "kind", "engines", "entity", "missed", "report"))
    binding_groups = Groups(reviewed, ("explained", "kind", "engines", "what", "mode", "cause"))

    def check_bindings(name: str, mode: str, lead: dict, others: dict[str, dict]) -> None:
        for other, result in others.items():
            if failed_hard(lead) or failed_hard(result):
                continue  # listed under failures
            for difference in compare_bindings(lead, result):
                difference |= {"kind": "binding", "mode": mode, "file": name, "engines": (bindings[0].name, other)}
                difference["explained"] = reviewed.explain(difference)
                difference["fails"] = not difference["explained"]
                binding_groups.add(difference, difference["what"], mode, difference["cause"])

    def check_votes(name: str, answers: dict[str, dict]) -> Counter:
        counts = Counter()
        slopifc = bindings[0].name if bindings else ""
        mine = answers.get(slopifc, {})
        for verdict in vote({e: r["products"] for e, r in answers.items()}):
            counts[verdict["kind"]] += 1
            if verdict["kind"] == "agree":
                continue
            verdict |= {"file": name, **judge_slopifc(verdict, slopifc, mine.get("flagged"), mine.get("flagged_truncated", False))}
            verdict["explained"] = reviewed.explain(verdict)
            verdict["fails"] = fails(verdict)
            verdict["shapes"] = {e: s and {k: v for k, v in s.items() if k != "type"} for e, s in verdict["shapes"].items()}
            groups.add(verdict, verdict["entity"], verdict["missed"], verdict["report"])
        return counts

    def rejections(name: str, answers: dict[str, dict], refused: dict[str, str]) -> list[dict]:
        """Engines that reject a file others read. slopifc is right to when most engines do."""
        found = []
        for engine, text in refused.items() if answers else ():
            error = {"kind": "open", "engines": (engine,), "file": name, "error": text}
            explained = reviewed.explain(error)
            found.append({**error, "explained": explained, "fails": is_slopifc(engine) and len(refused) <= len(answers) and not explained})
        return found

    def one_file(model) -> dict:
        name = f"{model.corpus}/{model.name}"
        failures, modes, origin_needed = [], {}, False

        def call(engine, *options) -> dict:
            result = run.call(engine, built, "geometry", model.path, *options, timeout=args.timeout)
            if failed := failure(engine, name, result):
                failures.append(failed)
            return result

        results = {e.name: call(e) for e in chosen}
        if bindings:
            lead, others = bindings[0], bindings[1:]
            nothing = results[lead.name]["ok"] and not results[lead.name]["products"]
            rebasing = [e for e in others if "origin" in e.operations] if "origin" in lead.operations else []
            rebased = call(lead, "--origin") if rebasing or nothing and "origin" in lead.operations else None
            origin_needed = bool(nothing and rebased and rebased["ok"] and rebased["products"])
            if rebasing:
                modes["origin"] = len(rebased.get("products", ()))
                check_bindings(name, "origin", rebased, {e.name: call(e, "--origin") for e in rebasing})
            if others:
                modes["default"] = len(results[lead.name].get("products", ()))
                check_bindings(name, "default", results[lead.name], {e.name: results[e.name] for e in others if e in rebasing or not origin_needed})
            if origin_needed:
                results[lead.name] = rebased
                # A binding that can't rebase is compared with the result that votes.
                check_bindings(name, "default", rebased, {e.name: results[e.name] for e in others if e not in rebasing})

        answers = {e.name: results[e.name] for e in voters if results[e.name]["ok"]}
        refused = {e.name: cut(results[e.name]["error"], 300) for e in voters if not results[e.name]["ok"]}
        soft = {e: text for e, text in refused.items() if not failed_hard(results[e])}
        compared = len(answers) > 1
        return {"votes": check_votes(name, answers) if compared else Counter(), "failures": failures, "modes": modes,
                "errors": rejections(name, answers, soft), "origin": [name] if origin_needed else [],
                "not_compared": [] if compared else [{"file": name, "errors": refused}]}

    results = each_file(one_file, args)
    gather = lambda key: [item for r in results for item in r[key]]
    for error in gather("errors"):
        if error["explained"]:
            reviewed.counts[error["explained"]] += 1
    silent = lambda g: g["missed"] and g["report"] == "silent"
    rows = sorted(groups.result(first=lambda g: g["report"] != "silent"), key=lambda g: not silent(g))  # stable
    modes = {m: {"files": sum(m in r["modes"] for r in results), "products": sum(r["modes"].get(m, 0) for r in results)} for m in ("default", "origin")}
    body = {"engines": [e.name for e in voters], "complete": is_full(args), "files": len(results),
            "votes": dict(sum((r["votes"] for r in results), Counter()).most_common()),
            "silent_misses": [g for g in rows if silent(g)], "groups": rows,
            "bindings": {"reference": bindings[0].name if bindings else None, "engines": [e.name for e in bindings[1:]],
                         "modes": modes, "groups": binding_groups.result()},
            "origin_needed": gather("origin"), "not_compared": gather("not_compared"),
            "errors": sorted(gather("errors"), key=lambda e: not e["fails"]), "explanations": reviewed.summary(),
            "failures": sorted(gather("failures"), key=lambda f: not f["fails"]), "stale": reviewed.stale() if is_full(args) else []}
    body["failed"] = any(x["fails"] for x in [*rows, *body["bindings"]["groups"], *body["errors"], *body["failures"]])
    print_summary(body, reviewed)
    run.write_result("geometry", built, body)
    return int(body["failed"])


def print_summary(body: dict, reviewed: Reviewed) -> None:
    print(f"{body['files']:,} files, voters: {', '.join(body['engines'])}")
    print("  " + ", ".join(f"{verdict} {count:,}" for verdict, count in body["votes"].items()))
    for group in [g for g in body["groups"] if not g["explained"] or g in body["silent_misses"]][:25]:
        example, state = group["examples"][0], "FAILS" if group["fails"] else "known" if group["explained"] else "other"
        who = "" if len(group["engines"]) > 1 else f" {group['engines'][0]}"
        told = f" ({'left out, ' if group['missed'] else ''}{group['report']})" if group["report"] else ""
        print(f"  {state} {group['count']:>6,}x {group['kind']}{who} {group['entity']}{told}  "
              f"{example['file']} #{example['id']}" + (f" and {group['files'] - 1} more files" if group["files"] > 1 else ""))
    bindings = body["bindings"]
    if bindings["engines"]:
        counts = ", ".join(f"{mode}: {m['files']:,} files, {m['products']:,} products" for mode, m in bindings["modes"].items())
        print(f"{', '.join(bindings['engines'])} against {bindings['reference']} ({counts}): {'identical' if not bindings['groups'] else 'different'}")
        for group in bindings["groups"][:25]:
            example = group["examples"][0]
            state = f"explained by {group['explained']}" if group["explained"] else "FAILS"
            print(f"  {state} {group['count']:>6,}x {group['what']} {group['engines'][1]} ({group['mode']}): "
                  f"{cut(example['reference'], 60)} | {cut(example['other'], 60)}  {example['file']} #{example['id']}")
    for name in body["origin_needed"]:
        print(f"  slopifc needed --origin: {name}")
    for item in body["errors"]:
        print(f"  {'FAILS' if item['fails'] else 'other'} {item['engines'][0]} rejects {item['file']}: {cut(item['error'], 160)}")
    print_ending(reviewed, body["failures"], body["stale"])
