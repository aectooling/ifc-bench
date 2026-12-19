"""Draws the FZK-Haus model as an axonometric wireframe into public/house.svg.

    uv run python site/scripts/house.py        after `uv run bench fetch`
"""
import math
from pathlib import Path

import ifcopenshell
import ifcopenshell.geom

ROOT = Path(__file__).resolve().parents[2]
file = ROOT / ".cache/corpora/web-ifc-models/tests/ifcfiles/public/AC20-FZK-Haus.ifc"
model = ifcopenshell.open(str(file))
settings = ifcopenshell.geom.settings()
settings.set("use-world-coords", True)

TURN, TILT = math.radians(35), math.radians(28)


def project(x, y, z):
    across, depth = x * math.cos(TURN) - y * math.sin(TURN), x * math.sin(TURN) + y * math.cos(TURN)
    return across, -(z * math.cos(TILT) + depth * math.sin(TILT))


segments = set()
for product in model.by_type("IfcElement"):
    if product.is_a("IfcOpeningElement") or not product.Representation:
        continue
    try:
        shape = ifcopenshell.geom.create_shape(settings, product).geometry
    except RuntimeError:
        continue
    v, e = shape.verts, shape.edges
    points = [project(*v[i:i + 3]) for i in range(0, len(v), 3)]
    for a, b in zip(e[::2], e[1::2]):
        segments.add(tuple(sorted((points[a], points[b]))))

xs, ys = [p[0] for s in segments for p in s], [p[1] for s in segments for p in s]
left, top, scale = min(xs), min(ys), 800 / (max(xs) - min(xs))
fit = lambda p: (round((p[0] - left) * scale), round((p[1] - top) * scale))
lines = {tuple(sorted((fit(a), fit(b)))) for a, b in segments}
lines = sorted(l for l in lines if l[0] != l[1])
path = "".join(f"M{a[0]} {a[1]}L{b[0]} {b[1]}" for a, b in lines)
svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="-1 -1 802 {round((max(ys) - top) * scale) + 2}">
<style>path {{ fill: none; stroke: #111; stroke-opacity: .75; stroke-width: 1; vector-effect: non-scaling-stroke }}
@media (prefers-color-scheme: dark) {{ path {{ stroke: #eee; stroke-opacity: .8 }} }}</style>
<path d="{path}"/>
</svg>
"""
(ROOT / "site/public/house.svg").write_text(svg, encoding="utf-8", newline="\n")
print(len(lines), "lines")
