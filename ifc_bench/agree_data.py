"""`bench data`: the reference engine against every other engine, entity by entity.

results/data.json, besides the fields run.write_result adds:

    reference, engines   names
    complete             true when nothing was filtered, so `stale` can be trusted
    files                number of files
    totals               {engine: {files, alone, values, differences, unexplained}}; files that both
                         engines opened, files that only this engine opened (so nothing in them was
                         compared), attribute values compared
    groups               differences that belong together, worst first:
      fails              unexplained, involves slopifc, and no engine of another kind agrees with slopifc
      explained          id of the entry in differences.toml, or null
      kind               open | schema | count | types | product | entity | type | arity | value
      engines            [reference, other]; two slopifc bindings if only one of them opens the file
      entity, attribute  type in capitals and attribute index; null when they vary or don't apply
      cause              what the file and its schema say about it (see `Source`), or null
      count, files       how often, and in how many files
      examples           [{file, id, entity, attribute, reference, other, record}]: both values in
                         short notation and the entity as written in the file (unexplained only)
    explanations         [{id, verdict, reason, count}] for every entry of differences.toml
    failures             crashes and timeouts: [{engine, file, what, error, fails}]
    stale                ids in differences.toml that matched nothing; only filled by a complete run
    failed               true when the exit code is 1
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from functools import cached_property, lru_cache

from . import engines, run
from .agree import Groups, Reviewed, add_arguments as common_arguments, build, cut, each_file, failure, is_full, is_slopifc, print_ending

REAL_TOLERANCE = 1e-12  # relative; the last digits of a decimal number may be parsed differently
SAME_SCHEMA = {"IFC4X3": "IFC4X3_ADD2"}  # two names for ISO 16739-1:2024
LOGICAL = {True: {"T", "TRUE"}, False: {"F", "FALSE"}, None: {"U", "UNKNOWN"}}


def add_arguments(parser) -> None:
    common_arguments(parser)
    parser.add_argument("--reference", default="ifcopenshell", help="engine the others are compared with (default: ifcopenshell)")


# --- what the file and its schema say ---------------------------------------------------------

class Schema:
    """Attribute counts and enumerations of one IFC schema, read from IfcOpenShell's copy of the EXPRESS files."""

    def __init__(self, name: str):
        from ifcopenshell import ifcopenshell_wrapper
        self._schema = ifcopenshell_wrapper.schema_by_name(SAME_SCHEMA.get(name, name))

    @lru_cache(maxsize=None)
    def attributes(self, entity: str) -> list[tuple[str, ...] | None] | None:
        """Per attribute its enumeration items, or None if it isn't an enumeration. None for an unknown entity."""
        try:
            declared = self._schema.declaration_by_name(entity).as_entity()
        except RuntimeError:
            return None
        return [_enumeration(a.type_of_attribute()) for a in declared.all_attributes()] if declared else None


def _enumeration(attribute_type) -> tuple[str, ...] | None:
    named = attribute_type.as_named_type()
    items = named.declared_type().as_enumeration_type() if named else None
    return tuple(items.enumeration_items()) if items else None


@lru_cache(maxsize=None)
def load_schema(name: str) -> Schema | None:
    try:
        return Schema(name)
    except RuntimeError:
        return None


RECORD = re.compile(r"#(\d+)\s*=\s*\w+\s*\(")
TOKEN = re.compile(r"'[^']*'|[(),]|[^'(),]+")


def split_record(text: str, start: int) -> list[str]:
    """The top-level arguments of the record whose first argument begins at `start`."""
    arguments, depth = [""], 1
    for match in TOKEN.finditer(text, start):
        token = match.group()
        depth += (token == "(") - (token == ")")
        if not depth:
            break
        if token == "," and depth == 1:
            arguments.append("")
        else:
            arguments[-1] += token
    return [a.strip() for a in arguments]


class Source:
    """One file as text, to find out why two engines read it differently.

    The causes are facts about the file, not about an engine:
      dangling reference          the attribute refers to an id that the file doesn't define
      reference to unknown type   ... to an entity whose type isn't in the schema
      unknown type                the entity's own type isn't in the schema
      wrong attribute count       the record has more or fewer attributes than the schema
      invalid enumeration value   the attribute isn't an enumeration, or the value isn't one of its items
      spelling                    the same boolean, logical, binary or schema, written differently
    """

    def __init__(self, text, types: dict[str, str], schema: Schema | None):
        self._text, self.types, self.schema = text, types, schema  # text: a function; types: {id: type} as any engine read it

    @cached_property
    def text(self) -> str:
        return self._text()

    @cached_property
    def starts(self) -> dict[str, tuple[int, int]]:
        return {m.group(1): m.span() for m in RECORD.finditer(self.text)}

    def record(self, entity_id: str) -> str | None:
        if entity_id not in self.starts:
            return None
        start, body = self.starts[entity_id]
        return f"{self.text[start:body]}{','.join(split_record(self.text, body))})"

    def arguments(self, entity_id: str) -> list[str]:
        return split_record(self.text, self.starts[entity_id][1]) if entity_id in self.starts else []

    def known(self, entity: str) -> bool:
        return not self.schema or self.schema.attributes(entity) is not None

    def arity_cause(self, entity_id: str, entity: str) -> str | None:
        wanted = self.schema and self.schema.attributes(entity)
        return "wrong attribute count" if wanted and len(self.arguments(entity_id)) != len(wanted) else None

    def value_cause(self, entity_id: str, entity: str, index: int, reference, other) -> str | None:
        arguments = self.arguments(entity_id)
        written = arguments[index] if index < len(arguments) else ""
        wanted = self.schema and self.schema.attributes(entity)
        if reference is None and wanted and index < len(wanted) and other and other[0] == "s":
            if written.upper() == f".{other[1].upper()}." and other[1].upper() not in (wanted[index] or ("T", "F", "U")):
                return "invalid enumeration value"
        targets = re.findall(r"#(\d+)", re.sub(r"'[^']*'", "", written))
        dangling = {t for t in targets if t not in self.types}
        unknown = {t for t in targets if t in self.types and not self.known(self.types[t])}
        # Only a cause if it accounts for everything: the reference has the other targets, in order ...
        if not dangling | unknown or references(reference) != [t for t in targets if t not in dangling | unknown]:
            return None
        # ... and the other engine failed on it, or returned what the file says.
        if not (other and other[0] == "!") and references(other) not in (targets, [t for t in targets if t not in dangling]):
            return None
        return "dangling reference" if dangling else "reference to unknown type"


def references(value) -> list[str]:
    if not value:
        return []
    if value[0] == "#":
        return [str(value[1])]
    children = value[1] if value[0] == "l" else value[2] if value[0] == "t" else []
    return [target for child in children for target in references(child)]


# --- comparison -------------------------------------------------------------------------------

def leaves(reference, other) -> Iterator[tuple]:
    """The innermost pairs of encoded values that differ."""
    if reference == other:
        return
    if reference and other and reference[0] == other[0]:
        if reference[0] == "r" and _close(float(reference[1]), float(other[1])):
            return
        if reference[0] == "l" and len(reference[1]) == len(other[1]):
            for pair in zip(reference[1], other[1]):
                yield from leaves(*pair)
            return
        if reference[0] == "t" and reference[1] == other[1] and len(reference[2]) == len(other[2]):
            for pair in zip(reference[2], other[2]):
                yield from leaves(*pair)
            return
    yield reference, other


def _close(a: float, b: float) -> bool:
    return a == b or abs(a - b) <= REAL_TOLERANCE * max(abs(a), abs(b))


def same_but_spelled(reference, other) -> bool:
    """One boolean, logical or binary value in two notations."""
    if not reference or not other:
        return False
    for a, b in ((reference, other), (other, reference)):
        if a[0] == "b" and b[0] == "s" and b[1].upper() in LOGICAL[a[1]]:
            return True
        if a[0] == "x" and b[0] == "s" and b[1] == bits(a[1]):
            return True
    both = [v[1].upper() for v in (reference, other) if v[0] == "s"]
    return len(both) == 2 and any(set(both) == names for names in LOGICAL.values())


def bits(step: str) -> str:
    """STEP binary text, a digit for the number of unused bits and then hexadecimal, as a bit string."""
    return "".join(f"{int(digit, 16):04b}" for digit in step[1:])[int(step[0]):]


def short(value) -> str:
    """An encoded value in a notation close to the file's."""
    if value is None:
        return "null"
    kind = value[0]
    if kind == "!":
        return f"error {value[1]}"
    if kind == "l":
        return f"({','.join(map(short, value[1]))})"
    if kind == "t":
        return f"{value[1]}({','.join(map(short, value[2]))})"
    if kind == "b":
        return {True: "true", False: "false", None: "unknown"}[value[1]]
    return {"s": "'{}'", "#": "#{}", "x": '"{}"'}.get(kind, "{}").format(value[1])


def entity_types(*results: dict) -> dict[str, str]:
    return {i: row[0] for result in results for i, row in result.get("rows", {}).items()}


def compare(reference: dict, other: dict, source: Source) -> Iterator[dict]:
    """Every difference between two successful `data` results of the same file."""
    def found(kind, a, b, cause=None, **where) -> dict:
        return {"kind": kind, "id": None, "entity": None, "attribute": None, **where, "reference": cut(a), "other": cut(b), "cause": cause}

    if reference["schema"] != other["schema"]:
        names = {SAME_SCHEMA.get(r["schema"], r["schema"]) for r in (reference, other)}
        yield found("schema", reference["schema"], other["schema"], "spelling" if len(names) == 1 else None)

    differing = {t: (reference["types"].get(t, 0), other["types"].get(t, 0)) for t in sorted(reference["types"].keys() | other["types"].keys())
                 if reference["types"].get(t, 0) != other["types"].get(t, 0)}
    unknown = {t for t in differing if not source.known(t)}
    if reference["count"] != other["count"]:
        accounted = other["count"] - reference["count"] == sum(differing[t][1] - differing[t][0] for t in unknown)
        yield found("count", reference["count"], other["count"], "unknown type" if accounted else None)
    for entity, (a, b) in differing.items():
        yield found("types", a, b, "unknown type" if entity in unknown else None, entity=entity)

    ours, theirs = ({tuple(p) for p in r["products"]} for r in (reference, other))
    only = [{p[0]: p for p in side} for side in (ours - theirs, theirs - ours)]
    for i in sorted(only[0].keys() | only[1].keys()):
        a, b = only[0].get(i), only[1].get(i)
        yield found("product", a, b, None if source.known((a or b)[1]) else "unknown type", id=i, entity=(a or b)[1])

    if "rows" not in reference or "rows" not in other:
        return
    for i in sorted(reference["rows"].keys() | other["rows"].keys(), key=int):
        a, b = reference["rows"].get(i), other["rows"].get(i)
        if a is None or b is None:
            entity = (a or b)[0]
            yield found("entity", a and a[0], b and b[0], None if source.known(entity) else "unknown type", id=int(i), entity=entity)
            continue
        if a == b:
            continue
        where = {"id": int(i), "entity": a[0]}
        if a[0] != b[0]:
            yield found("type", a[0], b[0], **where)
        if len(a[1]) != len(b[1]):
            yield found("arity", len(a[1]), len(b[1]), source.arity_cause(i, a[0]), **where)
        for index, (x, y) in enumerate(zip(a[1], b[1])):
            for p, q in leaves(x, y):
                cause = "spelling" if same_but_spelled(p, q) else source.value_cause(i, a[0], index, x, y)
                yield found("value", short(p), short(q), cause, attribute=index, **where)


def compare_open(reference: dict, other: dict) -> dict | None:
    """One engine rejects the file and the other reads it. Rejecting it together is agreement."""
    if reference["ok"] == other["ok"]:
        return None
    said = [cut("opened" if r["ok"] else r["error"]) for r in (reference, other)]
    return {"kind": "open", "id": None, "entity": None, "attribute": None, "reference": said[0], "other": said[1], "cause": None}


def compare_bindings(results: dict[str, dict]) -> list[dict]:
    """A file that one slopifc binding opens and another rejects, whatever the reference engine makes of it."""
    opened = [name for name, r in results.items() if r["ok"]]
    return [{**compare_open(results[opened[0]], r), "engines": (opened[0], name)} for name, r in results.items() if opened and not r["ok"]]


def mark_failing(differences: list[dict]) -> None:
    """An unexplained slopifc difference fails, unless an engine of another kind reads the same thing as slopifc."""
    def what(d: dict) -> tuple:
        return d["kind"], d["id"], d["entity"], d["attribute"], d["other"]

    backed = {what(d) for d in differences if not is_slopifc(d["engines"][1])}
    for d in differences:
        d["fails"] = not d.get("explained") and any(map(is_slopifc, d["engines"])) and not (what(d) in backed and not is_slopifc(d["engines"][0]))


# --- command ----------------------------------------------------------------------------------

def main(args, path) -> int:
    reference = engines.select(args.reference, "data")[0]
    others = [e for e in engines.select(args.engines, "data") if e.name != reference.name]
    built = build(path, [reference, *others])
    reviewed = Reviewed.load("data")
    groups = Groups(reviewed, ("explained", "kind", "engines", "entity", "attribute", "cause"))
    rows = {e.name: ("--rows",) if "rows" in e.operations else () for e in (reference, *others)}

    def read(engine, file) -> dict:
        result = run.call(engine, built, "data", file, *rows[engine.name], timeout=args.timeout)
        if rows[engine.name] and result["ok"] and "rows" not in result:
            return {"ok": False, "crash": True, "error": "the adapter left out the rows"}
        return result

    def one_file(model) -> tuple[dict, list]:
        name = f"{model.corpus}/{model.name}"
        base = read(reference, model.path)
        failures = [failure(reference, name, base)]
        counts, unexplained, bindings = {}, [], {}
        for engine in others:
            result = read(engine, model.path)
            failures.append(failure(engine, name, result))
            if engine.binding and not failures[-1]:
                bindings[engine.name] = {"ok": result["ok"], "error": result.get("error")}
            if failures[-1] or failures[0]:
                continue
            source = None
            if base["ok"] and result["ok"]:
                source = Source(lambda: model.path.read_text(encoding="latin-1"), entity_types(base, result), load_schema(base["schema"]))
                differences = compare(base, result, source)
            else:
                differences = filter(None, [compare_open(base, result)])
            both = "rows" in base and "rows" in result
            count = counts[engine.name] = {
                "files": int(base["ok"] and result["ok"]), "alone": int(result["ok"] and not base["ok"]), "differences": 0, "unexplained": 0,
                "values": sum(len(row[1]) for i, row in base["rows"].items() if i in result["rows"]) if both else 0}
            for difference in differences:
                difference |= {"file": name, "engines": (reference.name, engine.name), "fails": False}
                difference["explained"] = reviewed.explain(difference)
                count["differences"] += 1
                if difference["explained"]:
                    groups.add(difference)
                else:
                    count["unexplained"] += 1
                    if source and difference["id"] is not None:
                        difference["record"] = cut(source.record(str(difference["id"])), 400)
                    unexplained.append(difference)
        if failures[0] or not base["ok"]:  # otherwise the comparison with the reference already says it
            for difference in compare_bindings(bindings):
                difference |= {"file": name}
                difference["explained"] = reviewed.explain(difference)
                unexplained.append(difference)
        mark_failing(unexplained)
        for difference in unexplained:
            groups.add(difference, *(difference[k] for k in ("entity", "attribute", "cause")), _shape(difference["reference"]), _shape(difference["other"]))
        return counts, [f for f in failures if f]

    results = each_file(one_file, args)
    totals = {e.name: {k: sum(c[e.name][k] for c, _ in results if e.name in c) for k in ("files", "alone", "values", "differences", "unexplained")} for e in others}
    failures = sorted((f for _, found in results for f in found), key=lambda f: not f["fails"])
    stale = reviewed.stale() if is_full(args) else []
    body = {"reference": reference.name, "engines": [e.name for e in others], "complete": is_full(args), "files": len(results),
            "totals": totals, "groups": groups.result(), "explanations": reviewed.summary(), "failures": failures, "stale": stale}
    body["failed"] = any(x["fails"] for x in [*body["groups"], *failures])

    print(f"{len(results):,} files, compared with {reference.name}")
    for name, t in totals.items():
        print(f"  {name}: {t['files']:,} files ({t['alone']:,} more not compared), {t['values']:,} attribute values, {t['differences']:,} differences, {t['unexplained']:,} unexplained")
    for group in [g for g in body["groups"] if not g["explained"]][:20]:
        example = group["examples"][0]
        where = " ".join(str(x) for x in (group["entity"], group["attribute"]) if x is not None)
        print(f"  {'FAILS' if group['fails'] else 'other'} {group['count']:>6,}x {group['kind']} {where} {group['engines'][1]}: "
              f"{cut(example['reference'], 60)} | {cut(example['other'], 60)}  {example['file']} #{example['id']}")
    print_ending(reviewed, failures, stale)
    run.write_result("data", built, body)
    return int(body["failed"])


def _shape(text: str) -> str:
    """Values that differ only in their numbers and strings belong to one group."""
    return re.sub(r"\d+", "0", re.sub(r"'[^']*'", "''", text))[:40]

