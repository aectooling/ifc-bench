"""slopifc through its command line program, zigcconvert.

What the CLI can't do, so `slopifc-cli` doesn't list it:
- rows: its JSON export writes the real 3. and the integer 3 both as `3`.
- time: a process has no separate open, extract and geometry to time. The `ms` of
  `geometry` is the whole conversion: start, parse, tessellate, write the OBJ.
- ids: there is no command for it.

The JSON export gives each entity's type but not its supertypes, so `data` takes
the list of IfcProduct types from the IFC schema shipped with IfcOpenShell, or from
IFC4X3_ADD2 for the interim schemas IfcOpenShell lacks.
"""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np

import common

CLI = Path(os.environ["SLOPIFC_DIR"]) / "zig-out/bin" / ("zigcconvert.exe" if os.name == "nt" else "zigcconvert")


def cli(*arguments):
    done = subprocess.run([str(CLI), *map(str, arguments)], capture_output=True, encoding="utf-8", errors="replace")
    if done.returncode:
        raise RuntimeError(f"exit status {done.returncode}: {done.stderr.strip()}")


def is_product(schema, name):
    try:
        return schema.declaration_by_name(name)._is("IfcProduct")
    except RuntimeError:  # a type the schema does not have
        return False


def data(args):
    import ifcopenshell
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / "model.json"
        cli("convert", args.file, "--output", output)
        model = json.loads(output.read_text(encoding="utf-8"))
    try:
        schema = ifcopenshell.schema_by_name(model["metadata"]["schema"])
    except Exception:
        schema = ifcopenshell.schema_by_name("IFC4X3_ADD2")
    kinds = {t for t in model["typeCounts"] if is_product(schema, t)}
    return {"schema": model["metadata"]["schema"], "count": model["metadata"]["instanceCount"], "types": model["typeCounts"],
            "products": [(e["id"], e["type"], e["args"][0], e["args"][2]) for e in model["entities"] if e["type"] in kinds]}


def geometry(args):
    with tempfile.TemporaryDirectory() as folder:
        output, report = Path(folder) / "model.obj", Path(folder) / "report.json"
        _, ms = common.timed(lambda: cli("convert", args.file, "--output", output, "--geometry-report", report,
                                         "--geometry-mode", "best_effort", "--diagnostic-capacity", 4000,
                                         "--curve-chord-error-metres", common.CHORD_ERROR_METRES,
                                         "--curve-max-angle-radians", common.MAX_ANGLE_RADIANS))
        products = read_obj(output)
        report = json.loads(report.read_text(encoding="utf-8"))
    flagged = sorted({int(record["product_id"]) for record in report["records"]})
    return {"ms": ms, "products": products, "flagged": flagged, "flagged_truncated": report["truncated"]}


def read_obj(path):
    """Objects are named IFCWALL_20 or IFCWALL_20_<item>; vertices are Y up, in the file's length unit."""
    scale, objects = None, []
    with open(path, encoding="utf-8") as lines:
        for line in lines:
            if line.startswith("v "):
                objects[-1][1].append(line[2:].split())
            elif line.startswith("f "):
                objects[-1][2].append([corner.split("/")[0] for corner in line[2:].split()])
            elif line.startswith("o "):
                objects.append((line[2:].strip(), [], []))
            elif line.startswith("# length unit to metres: "):
                scale = float(line.rsplit(" ", 1)[1])
    meshes, first = common.Meshes(), 1
    for name, vertices, faces in objects:
        x, y, z = np.array(vertices, dtype="f8").T * scale
        product = re.match(r"(IFC\w+?)_(\d+)", name, re.IGNORECASE)
        if product:  # a solid that belongs to no product is named ExtrudedAreaSolid_<id>
            meshes.add(int(product[2]), product[1], np.column_stack([x, -z, y]), np.array(faces, dtype="i8") - first)
        first += len(vertices)
    return meshes.result()


def save(args):
    with tempfile.TemporaryDirectory() as folder:
        spec = Path(folder) / "nothing.json"
        spec.write_text('{"version": 1, "operations": []}', encoding="utf-8")
        cli("edit", args.file, "--spec", spec, "--output", args.out)
    return {}


common.run({"data": data, "geometry": geometry, "save": save})
