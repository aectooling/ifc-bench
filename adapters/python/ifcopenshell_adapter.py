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


def shapes(model, world, exclude=None):
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", world)
    iterator = ifcopenshell.geom.iterator(settings, model, threads(), exclude=exclude)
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
        return [(s.id, s.type, np.array(s.geometry.verts).reshape(-1, 3), np.array(s.geometry.faces).reshape(-1, 3),
                 np.array(s.geometry.item_ids)) for s in shapes(model, True)]

    found, ms = common.timed(collect)
    meshes, volumes = common.Meshes(), {}
    for product, name, vertices, triangles, items in found:
        # A mirrored item keeps its source winding, so each item's volume counts as positive.
        volume = 0.0
        for item in np.unique(items):
            part = common.Meshes()
            part.add(product, name, vertices, triangles[items == item])
            volume += abs(part.products[str(product)]["volume"])
        meshes.add(product, name, vertices, triangles)
        volumes[str(product)] = volumes.get(str(product), 0.0) + volume
    products = {key: {**value, "volume": volumes[key]} for key, value in meshes.result().items()}
    return {"ms": ms, "products": products, "flagged": None, "flagged_truncated": False}


def extract(model):
    return [(e.is_a(), e.GlobalId, e.Name) for e in model.by_type("IfcProduct")]


def triangulate(model):
    found = set()
    for shape in shapes(model, False, exclude=["IfcOpeningElement", "IfcSpace"]):  # as IfcConvert does
        shape.geometry.verts_buffer
        if shape.geometry.faces_buffer:
            found.add(shape.id)
    return found


def time(args):
    work = {"open": lambda model: model, "extract": extract, "geometry": triangulate}[args.what]
    lazy = args.what != "geometry"  # the fastest way to open; its geometry iterator crashes on lazy files with several threads
    work(ifcopenshell.open(args.warm, lazy=lazy))
    found, ms = common.timed(lambda: work(ifcopenshell.open(args.file, lazy=lazy)))
    return {"ms": ms, "items": sum(1 for _ in found)}


def save(args):
    ifcopenshell.open(args.file).write(args.out)
    return {}


def ids(args):
    from ifctester import ids as tester
    try:
        specifications = tester.open(args.ids, validate=True)
    except (tester.IdsXmlValidationError, SyntaxError) as error:  # SyntaxError: XML that does not parse
        error.extra = {"invalid": True}
        raise
    specifications.validate(ifcopenshell.open(args.file))  # its default evaluates every ifcVersion
    return {"specifications": ["pass" if s.status else "fail" for s in specifications.specifications]}


common.run({"data": data, "geometry": geometry, "time": time, "save": save, "ids": ids})
