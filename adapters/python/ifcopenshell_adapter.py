"""IfcOpenShell, from the version pinned in uv.lock."""
import os

import ifcopenshell
import ifcopenshell.geom

import common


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
    if isinstance(value, ifcopenshell.entity_instance):
        if value.id():
            return ["#", value.id()]
        return ["t", value.is_a().upper(), [encode(v) for v in value]]
    if isinstance(value, (list, tuple)):
        return ["l", [encode(v) for v in value]]
    raise TypeError(f"no encoding for {type(value).__name__}")


def attributes(entity):
    for index in range(len(entity)):
        try:
            yield encode(entity[index])
        except RuntimeError as error:
            yield ["!", type(error).__name__]


def data(args):
    model = ifcopenshell.open(args.file)
    types, rows, count = {}, {}, 0
    for entity in model:
        count += 1
        name = entity.is_a().upper()
        types[name] = types.get(name, 0) + 1
        if args.rows:
            rows[entity.id()] = [name, list(attributes(entity))]
    products = [(e.id(), e.is_a().upper(), e.GlobalId, e.Name) for e in model.by_type("IfcProduct")]
    result = {"schema": model.schema, "count": count, "types": types, "products": products}
    return {**result, "rows": rows} if args.rows else result


def shapes(model, world):
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", world)
    iterator = ifcopenshell.geom.iterator(settings, model, threads())
    if iterator.initialize():
        while True:
            yield iterator.get()
            if not iterator.next():
                break


def threads():
    return int(os.environ.get("IFC_BENCH_THREADS", "1"))


def geometry(args):
    import numpy as np
    model = ifcopenshell.open(args.file)

    def collect():
        return [(s.id, s.type, np.array(s.geometry.verts).reshape(-1, 3), np.array(s.geometry.faces).reshape(-1, 3))
                for s in shapes(model, True)]

    found, ms = common.timed(collect)
    meshes = common.Meshes()
    for product, name, vertices, triangles in found:
        meshes.add(product, name, vertices, triangles)
    return {"ms": ms, "products": meshes.result(), "flagged": None, "flagged_truncated": False}


def time(args):
    ifcopenshell.open(args.warm)
    model, ms = common.timed(lambda: ifcopenshell.open(args.file))
    if args.what == "open":
        return {"ms": ms, "items": sum(1 for _ in model)}
    if args.what == "extract":
        rows, ms = common.timed(lambda: [(e.is_a(), e.GlobalId, e.Name) for e in model.by_type("IfcProduct")])
        return {"ms": ms, "items": len(rows)}

    def build():
        count = 0
        for shape in shapes(model, False):
            shape.geometry.verts_buffer, shape.geometry.faces_buffer
            count += 1
        return count

    count, ms = common.timed(build)
    return {"ms": ms, "items": count}


def save(args):
    ifcopenshell.open(args.file).write(args.out)
    return {}


def ids(args):
    from ifctester import ids as tester
    try:
        specifications = tester.open(args.ids, validate=True)
    except Exception as error:
        error.extra = {"invalid": True}
        raise
    specifications.validate(ifcopenshell.open(args.file), should_filter_version=True)
    return {"specifications": [("pass" if s.status else "fail") if s.is_ifc_version else "skipped"
                               for s in specifications.specifications]}


common.run({"data": data, "geometry": geometry, "time": time, "save": save, "ids": ids})
