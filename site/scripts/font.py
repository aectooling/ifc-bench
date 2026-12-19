"""Draws the site's single-stroke CAD font on a 4 x 6 grid into public/fonts.

    uv run --no-project --with fonttools --with brotli python site/scripts/font.py

 Capitals only: lower case maps to the same shapes.

Each glyph is strokes separated by spaces; each point is two characters, x then y ("a" is -1).
"""
import math
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

ROUND = "100105163645413010"
GLYPHS = {
    "A": "0004264440 0242", "B": "00063645443303 3342413000", "C": "4536160501103041", "D": "00063645413000",
    "E": "46060040 0333", "F": "460600 0333", "G": "45361605011030414323", "H": "0006 4046 0343", "I": "1030 2026 1636",
    "J": "0110304146", "K": "0006 4602 1340", "L": "060040", "M": "0006234640", "N": "00064046", "O": ROUND,
    "P": "00063645443303", "Q": ROUND + " 2240", "R": "00063645443303 2340", "S": "453616050413334241301001",
    "T": "0646 2620", "U": "060110304146", "V": "062046", "W": "0610233046", "X": "0046 0640", "Y": "062346 2320", "Z": "06460040",
    "0": ROUND, "1": "152620 1030", "2": "05163645440040", "3": "0516364544334241301001 3313", "4": "30360242",
    "5": "460604344341301001", "6": "4536160501103041423303", "7": "064610", "8": "13040516364544331302011030414233",
    "9": "0110304145361605041343", " ": "", ".": "2020", ",": "21201a", "-": "1333", "/": "0046", ":": "2121 2424",
    "(": "36242230", ")": "16242210", "[": "36161030", "]": "16363010", "<": "451341", ">": "053301",
    "%": "0046 0506161505 3031414030", "'": "2624", '"': "1614 3634", "=": "0242 0444", "+": "0343 2125", "_": "0a4a",
    "?": "051636454423 2322 2020", "!": "2622 2020", "#": "1016 3036 0242 0444", "&": "40051625240201102042", "\u00b7": "2323",
}
X, Y, SIDE, ADVANCE = 105, 115, 90, 600


def point(pair):
    return SIDE + int(pair[0]) * X, (-1 if pair[1] == "a" else int(pair[1])) * Y


def contour(pen, points):
    points = [(round(x), round(y)) for x, y in points]
    pen.moveTo(points[0])
    for p in points[1:]:
        pen.lineTo(p)
    pen.closePath()


def draw(strokes, width):
    pen = TTGlyphPen(None)
    for stroke in strokes.split():
        points = [point(stroke[i:i + 2]) for i in range(0, len(stroke), 2)]
        dot = len(set(points)) == 1
        for x, y in dict.fromkeys(points):  # round joints and ends
            half = width / 2 * (1.5 if dot else 1)
            contour(pen, [(x + half * math.cos(-k * math.pi / 4), y + half * math.sin(-k * math.pi / 4)) for k in range(8)])
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            length = math.hypot(bx - ax, by - ay)
            if length:
                nx, ny = -(by - ay) / length * half, (bx - ax) / length * half
                contour(pen, [(ax + nx, ay + ny), (bx + nx, by + ny), (bx - nx, by - ny), (ax - nx, ay - ny)])
    glyph = pen.glyph()
    if glyph.numberOfContours > 0:
        glyph.flags[0] |= 0x40  # overlapping contours
    return glyph


def build(width, weight, path):
    names = {c: f"u{ord(c):04X}" for c in GLYPHS}
    cmap = {ord(c): n for c, n in names.items()} | {ord(c.lower()): n for c, n in names.items()}
    glyphs = {".notdef": draw("0006464000", width)} | {names[c]: draw(s, width) for c, s in GLYPHS.items()}
    font = FontBuilder(1000, isTTF=True)
    font.setupGlyphOrder(list(glyphs))
    font.setupCharacterMap(cmap)
    font.setupGlyf(glyphs)
    table = font.font["glyf"]
    font.setupHorizontalMetrics({n: (ADVANCE, getattr(table[n], "xMin", 0)) for n in glyphs})
    font.setupHorizontalHeader(ascent=850, descent=-250)
    font.setupNameTable({"familyName": "Bench Stroke", "styleName": str(weight)})
    font.setupOS2(sTypoAscender=850, sTypoDescender=-250, usWinAscent=850, usWinDescent=250, usWeightClass=weight)
    font.setupPost(isFixedPitch=1)
    font.font.flavor = "woff2"
    font.save(path)


out = Path(__file__).resolve().parents[1] / "public/fonts"
build(78, 400, out / "stroke-400.woff2")
build(34, 100, out / "stroke-100.woff2")
