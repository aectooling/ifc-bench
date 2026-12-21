"""Shared by the Python adapters: arguments, result line and mesh statistics. See docs/protocol.md."""
import argparse
import json
import math
import sys
import time


def arguments():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["data", "geometry", "time", "save", "ids"])
    parser.add_argument("file")
    parser.add_argument("--rows", action="store_true")
    parser.add_argument("--what", choices=["open", "extract", "geometry"])
    parser.add_argument("--warm")
    parser.add_argument("--out")
    parser.add_argument("--ids")
    return parser.parse_args()


def run(operations):
    args = arguments()
    try:
        result = {"ok": True, **operations[args.operation](args)}
    except Exception as error:
        extra = getattr(error, "extra", None)  # ours is a dict; slopifc's own errors have an `extra` too
        result = {"ok": False, "error": f"{type(error).__name__}: {error}"[:400], **(extra if isinstance(extra, dict) else {})}
    sys.stdout.write("\n@@" + json.dumps(result) + "\n")
    sys.stdout.flush()


# Every slopifc adapter asks for this curve sampling, see `geometry` in docs/protocol.md.
CHORD_ERROR_METRES, MAX_ANGLE_RADIANS = 0.0005, 0.35


def timed(work):
    started = time.perf_counter()
    value = work()
    return value, (time.perf_counter() - started) * 1e3


def step_binary(data, bits):
    """STEP text: the unused bit count, then hex digits padded on the left."""
    unused = -bits % 4
    digits = (bits + unused) // 4
    return f"{unused}{int.from_bytes(data, 'big') >> (len(data) * 8 - bits):0{digits}X}" if digits else "0"


class Meshes:
    """Accumulates triangles, signed volume and bounds per product. Vertices are world metres, Z up."""

    def __init__(self):
        self.products = {}
        self.centres = {}  # one per product: a closed shape may arrive as several open meshes

    def add(self, product, type_name, vertices, triangles):
        import numpy as np
        entry = self.products.setdefault(str(product), {
            "type": type_name.upper(), "triangles": 0, "volume": 0.0, "min": [math.inf] * 3, "max": [-math.inf] * 3})
        if not len(triangles):
            return
        v = np.asarray(vertices, dtype=np.float64)
        t = np.asarray(triangles, dtype=np.int64)
        used = v[np.unique(t)]
        centred = v - self.centres.setdefault(str(product), used.mean(axis=0))  # avoids cancellation far from the origin
        a, b, c = centred[t[:, 0]], centred[t[:, 1]], centred[t[:, 2]]
        entry["volume"] += float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6)
        entry["triangles"] += len(t)
        entry["min"] = [min(x, float(y)) for x, y in zip(entry["min"], used.min(axis=0))]
        entry["max"] = [max(x, float(y)) for x, y in zip(entry["max"], used.max(axis=0))]

    def result(self):
        return {key: value for key, value in self.products.items() if value["triangles"]}
