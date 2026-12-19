"""slopifc through its Python binding, imported straight from the checkout under test."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.environ["SLOPIFC_DIR"]) / "packages/python/src"))
import slopifc  # noqa: E402

import common  # noqa: E402


def encode(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return ["b", value]
    if isinstance(value, int):
        return ["i", value]
    if isinstance(value, float):
        return ["r", repr(value)]
    if isinstance(value, str):
        return ["s", value]
    if isinstance(value, slopifc.TypedValue):
        return ["t", value.type_name.upper(), [encode(v) for v in value.values]]
    if isinstance(value, slopifc.Entity):
        return ["#", value.id]
    if isinstance(value, slopifc.BinaryValue):
        return ["x", step_binary(value)]
    if isinstance(value, (list, tuple)):
        return ["l", [encode(v) for v in value]]
    raise TypeError(f"no encoding for {type(value).__name__}")


def step_binary(value):
    """STEP text: the unused bit count, then hex digits padded on the left."""
    unused = -value.bit_length % 4
    digits = (value.bit_length + unused) // 4
    number = int.from_bytes(value.data, "big") >> (len(value.data) * 8 - value.bit_length) if value.bit_length else 0
    return f"{unused}{number:0{digits}X}" if digits else "0"


def attributes(entity):
    for index in range(entity._attr_count()):
        try:
            yield encode(entity[index])
        except KeyError as error:
            yield ["!", type(error).__name__]


def products(model):
    return [(e.id, e.type, e.GlobalId, e.Name) for e in model.by_type("IfcProduct")]


def data(args):
    model = slopifc.open(args.file)
    types, rows, count = {}, {}, 0
    for entity in model:
        count += 1
        types[entity.type] = types.get(entity.type, 0) + 1
        if args.rows:
            rows[entity.id] = [entity.type, list(attributes(entity))]
    result = {"schema": model.schema, "count": count, "types": types, "products": products(model)}
    return {**result, "rows": rows} if args.rows else result


def geometry(args):
    model = slopifc.open(args.file)
    options = slopifc.GeometryOptions(diagnostics="best_effort", diagnostic_capacity=4000, coordinate_to_origin=args.origin)
    prepared, ms = common.timed(lambda: model.prepare_geometry(options))
    meshes, names = common.Meshes(), {}
    for index, row in enumerate(prepared.instances.entity_indices):
        product = int(prepared.entities.express_ids[int(row)])
        if product not in names:
            names[product] = model.by_id(product).type
        mesh = prepared.instance_mesh(index)
        meshes.add(product, names[product], mesh.vertices, mesh.triangles)
    flagged = sorted({int(r["product_id"]) for r in prepared.report["records"]})
    return {"ms": ms, "products": meshes.result(), "flagged": flagged, "flagged_truncated": prepared.report["truncated"]}


def time(args):
    import numpy  # noqa: F401  (imported by the binding on first use; keep it out of the timer)
    work = {
        "open": lambda model: None,
        "extract": lambda model: [(e.type, e.GlobalId, e.Name) for e in model.by_type("IfcProduct")],
        "geometry": lambda model: model.prepare_geometry(slopifc.GeometryOptions(coordinate_to_origin=True)),
    }[args.what]
    work(slopifc.open_bytes(Path(args.warm).read_bytes()))
    raw = Path(args.file).read_bytes()
    model, ms = common.timed(lambda: slopifc.open_bytes(raw))
    if args.what == "open":
        return {"ms": ms, "items": len(model)}
    found, ms = common.timed(lambda: work(model))
    return {"ms": ms, "items": len(found) if args.what == "extract" else len(set(found.instances.entity_indices.tolist()))}


def save(args):
    with slopifc.open_for_edit(args.file) as model:
        model.save(args.out)
    return {}


def ids(args):
    from slopifc.ids import compile_ids
    try:
        program = compile_ids(Path(args.ids).read_text(encoding="utf-8-sig"))
    except Exception as error:
        error.extra = {"invalid": True}
        raise
    with slopifc.open_for_edit(args.file) as model:
        report = model.run_ids(program)
    return {"specifications": [s["status"] for s in report["specifications"]]}


common.run({"data": data, "geometry": geometry, "time": time, "save": save, "ids": ids})
