"""slopifc through its C ABI (include/slopifc_native.h), called with ctypes.

No `ids`: the C ABI only evaluates compiled IDS programs, and the XML compiler
lives in the other bindings. `time:extract` includes the ctypes call overhead.
"""
import ctypes
import json
import os
from ctypes import POINTER, byref, c_char_p, c_double, c_int64, c_uint8, c_uint32, c_uint64, c_void_p
from pathlib import Path

import numpy as np

import common

lib = ctypes.CDLL(os.environ["SLOPIFC_NATIVE"])
lib.slopifc_native_last_error.restype = c_char_p
lib.slopifc_native_edit_last_error.restype = c_char_p
lib.slopifc_geometry_descriptor.restype = c_void_p
HEADER = [("abi_version", c_uint32), ("descriptor_size", c_uint32), ("reserved", c_uint64)]
BUILDING, SUBTRACT_OPENINGS, TO_ORIGIN, BOUNDS, NORMALS = 0x08, 0x20, 0x40, 0x80, 0x100
FLAGS = BUILDING | SUBTRACT_OPENINGS | BOUNDS | NORMALS
BEST_EFFORT = 1


class Span(ctypes.Structure):
    _fields_ = [("ptr", c_void_p), ("len", c_uint64)]

    def text(self):
        return ctypes.string_at(self.ptr, self.len).decode("utf-8")

    def array(self, dtype):
        return np.frombuffer(ctypes.string_at(self.ptr, self.len * np.dtype(dtype).itemsize), dtype)


class Text(ctypes.Structure):
    _fields_ = [*HEADER, ("text", Span)]


class Value(ctypes.Structure):
    _fields_ = [*HEADER, ("kind", c_uint8), ("reserved_kind", c_uint8 * 7), ("child_count", c_uint64),
                ("integer", c_int64), ("real", c_double), ("text", Span), ("ref_id", c_uint64),
                ("binary", Span), ("bit_length", c_uint64)]


class Entity(ctypes.Structure):
    _fields_ = [*HEADER, ("id", c_uint64), ("type_id", c_uint32), ("attribute_count", c_uint32),
                ("type_name", Span), ("guid", Span)]


class TypeCount(ctypes.Structure):
    _fields_ = [*HEADER, ("count", c_uint64), ("type_id", c_uint32), ("reserved_type", c_uint32), ("name", Span)]


class Render(ctypes.Structure):
    _fields_ = [(name, c_uint32) for name in (
        "abi_version", "descriptor_size", "feature_flags", "vertex_stride", "geometry_count", "instance_count",
        "batch_count", "material_count", "entity_count", "reserved")] + [(name, Span) for name in (
            "geometry_vertex_offsets", "geometry_vertex_counts", "geometry_index_offsets", "geometry_index_counts",
            "geometry_bounds", "geometry_representation_item_ids", "instance_geometry_indices",
            "instance_material_indices", "instance_entity_indices", "instance_matrices", "instance_flags",
            "batch_geometry_indices", "batch_material_indices", "batch_instance_offsets", "batch_instance_counts",
            "batch_flags", "material_rgba", "material_name_data", "material_name_offsets", "entity_express_ids",
            "entity_type_ids", "model_origin", "world_from_model", "model_bounds", "vertex_chunks", "index_chunks",
            "geometry_vertex_chunk_indices", "geometry_index_chunk_indices")]


def check(status, last_error=lib.slopifc_native_last_error):
    if status:
        raise RuntimeError(f"status {status}: {(last_error() or b'').decode('utf-8')}")


def open_bytes(raw):
    model = c_void_p()
    check(lib.slopifc_native_open_bytes(raw, c_uint64(len(raw)), byref(model)))
    return model


def open_path(path):
    raw, model = path.encode("utf-8"), c_void_p()
    check(lib.slopifc_native_open_path(raw, c_uint64(len(raw)), byref(model)))
    return model


def entity_count(model):
    count = c_uint64()
    check(lib.slopifc_native_count(model, byref(count)))
    return count.value


def value(model, entity, *path):
    result = Value()
    check(lib.slopifc_native_value(model, c_uint64(entity), (c_uint64 * len(path))(*path), c_uint64(len(path)), byref(result)))
    return result


def encode(model, entity, *path):
    v = value(model, entity, *path)
    if v.kind in (0, 1):  # omitted, derived
        return None
    if v.kind == 2:
        return ["i", v.integer]
    if v.kind == 3:
        return ["r", repr(v.real)]
    if v.kind in (4, 5):  # string, enumeration
        return ["s", v.text.text()]
    if v.kind == 6:
        return ["#", v.ref_id]
    if v.kind == 9:
        return ["x", step_binary(ctypes.string_at(v.binary.ptr, v.binary.len), v.bit_length)]
    children = [encode(model, entity, *path, index) for index in range(v.child_count)]
    return ["l", children] if v.kind == 7 else ["t", v.text.text().upper(), children]


def step_binary(data, bits):
    """STEP text: the unused bit count, then hex digits padded on the left."""
    unused = -bits % 4
    digits = (bits + unused) // 4
    return f"{unused}{int.from_bytes(data, 'big') >> (len(data) * 8 - bits):0{digits}X}" if digits else "0"


def products(model):
    """Two bulk calls for ids, types and GlobalIds. Name has no bulk call, so it takes one per product."""
    name, count = b"IFCPRODUCT", c_uint64()
    query = lambda ids, size: check(lib.slopifc_native_query_type(
        model, name, c_uint64(len(name)), 1, ids, c_uint64(size), byref(count)))
    query(None, 0)
    ids, rows = (c_uint64 * count.value)(), (Entity * count.value)()
    if not count.value:
        return []
    query(ids, count.value)
    check(lib.slopifc_native_metadata(model, ids, count, rows, count))
    result = []
    for row in rows:
        label = value(model, row.id, 2)
        result.append((row.id, row.type_name.text(), row.guid.text() or None, label.text.text() if label.kind else None))
    return result


def data(args):
    model = open_path(args.file)
    schema, required = Text(), c_uint64()
    check(lib.slopifc_native_schema(model, byref(schema)))
    check(lib.slopifc_native_type_counts(model, None, c_uint64(0), byref(required)))
    counts = (TypeCount * required.value)()
    check(lib.slopifc_native_type_counts(model, counts, required, byref(required)))
    result = {"schema": schema.text.text(), "count": entity_count(model),
              "types": {row.name.text().upper(): row.count for row in counts}, "products": products(model)}
    if args.rows:
        rows, entity = {}, Entity()
        for index in range(result["count"]):
            check(lib.slopifc_native_entity_at(model, c_uint64(index), byref(entity)))
            rows[entity.id] = [entity.type_name.text().upper(),
                               [encode(model, entity.id, i) for i in range(entity.attribute_count)]]
        result["rows"] = rows
    return result


def geometry(args):
    model, prepared, report = open_path(args.file), c_void_p(), c_void_p()
    flags = FLAGS | (TO_ORIGIN if args.origin else 0)
    status, ms = common.timed(lambda: lib.slopifc_native_geometry_prepare_reported(
        model, flags, BEST_EFFORT, c_uint64(4000), 0, None, c_uint64(0), None, byref(prepared), byref(report)))
    check(status)
    text = Span()
    check(lib.slopifc_native_geometry_report_json(report, byref(text, 0), byref(text, 8)))
    report = json.loads(text.text())
    flagged = sorted({int(record["product_id"]) for record in report["records"]})
    return {"ms": ms, "products": meshes(model, prepared), "flagged": flagged, "flagged_truncated": report["truncated"]}


def meshes(model, prepared):
    d = Render.from_address(lib.slopifc_geometry_descriptor(prepared))
    u32 = {name: getattr(d, name).array("u4") for name, _ in Render._fields_ if name.startswith("geometry_")
           and name.endswith(("offsets", "counts", "chunk_indices"))}
    vertex_chunks = [Span.from_buffer_copy(c).array("f4").reshape(-1, d.vertex_stride)[:, :3] for c in d.vertex_chunks.array("V16")]
    index_chunks = [Span.from_buffer_copy(c).array("u4") for c in d.index_chunks.array("V16")]
    ids = d.entity_express_ids.array("u8")
    world = d.world_from_model.array("f8").reshape(4, 4).T  # matrices are column-major
    matrices = d.instance_matrices.array("f4").reshape(-1, 4, 4).transpose(0, 2, 1).astype("f8")
    result, entity, names = common.Meshes(), Entity(), {}
    for g, owner, matrix, flags in zip(d.instance_geometry_indices.array("u4"), d.instance_entity_indices.array("u4"),
                                       matrices, d.instance_flags.array("u1")):
        product = int(ids[owner])
        if product not in names:
            check(lib.slopifc_native_entity(model, c_uint64(product), byref(entity)))
            names[product] = entity.type_name.text()
        start, first = int(u32["geometry_vertex_offsets"][g]), int(u32["geometry_index_offsets"][g])
        vertices = vertex_chunks[u32["geometry_vertex_chunk_indices"][g]][start:start + int(u32["geometry_vertex_counts"][g])]
        triangles = index_chunks[u32["geometry_index_chunk_indices"][g]][first:first + int(u32["geometry_index_counts"][g])]
        triangles = triangles.reshape(-1, 3).astype("i8") - start
        placed = world @ matrix
        # Flag 1: a reflected placement, which turns the winding inside out.
        result.add(product, names[product], vertices @ placed[:3, :3].T + placed[:3, 3], triangles[:, ::-1] if flags & 1 else triangles)
    return result.result()


def prepare(model):
    prepared = c_void_p()
    check(lib.slopifc_native_geometry_prepare(model, FLAGS | TO_ORIGIN, None, byref(prepared)))
    return prepared


def time(args):
    work = {"open": lambda model: None, "extract": products, "geometry": prepare}[args.what]
    work(open_bytes(Path(args.warm).read_bytes()))
    raw = Path(args.file).read_bytes()
    model, ms = common.timed(lambda: open_bytes(raw))
    if args.what == "open":
        return {"ms": ms, "items": entity_count(model)}
    found, ms = common.timed(lambda: work(model))
    if args.what == "extract":
        return {"ms": ms, "items": len(found)}
    scene = Render.from_address(lib.slopifc_geometry_descriptor(found))
    return {"ms": ms, "items": len(np.unique(scene.instance_entity_indices.array("u4")))}


def save(args):
    edit_error = lib.slopifc_native_edit_last_error
    model, outcome, receipt = c_void_p(), c_void_p(), c_void_p()
    source, target = args.file.encode("utf-8"), args.out.encode("utf-8")
    check(lib.slopifc_native_edit_open_path(source, c_uint64(len(source)), None, byref(model), None), edit_error)
    check(lib.slopifc_native_edit_save_publish_path(
        model, target, c_uint64(len(target)), None, byref(outcome), byref(receipt), None), edit_error)
    return {}


common.run({"data": data, "geometry": geometry, "time": time, "save": save})
