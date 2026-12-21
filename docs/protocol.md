# Adapter protocol

An adapter is one small program per engine (or per slopifc binding). `ifc_bench`
starts a **fresh process for every call**, so a crash or a memory leak in one
engine can't affect another.

```
<adapter> <operation> <file> [options]
```

The last line of stdout that starts with `@@` is the result, as one JSON object.
Everything else on stdout and stderr is ignored unless the call fails. If the
library throws, print `@@{"ok": false, "error": "..."}`. A process that dies
without a result line is recorded as a crash.

Environment set for every adapter:

| Variable | Meaning |
|---|---|
| `SLOPIFC_DIR` | Absolute path of the slopifc checkout under test |
| `SLOPIFC_NATIVE` | Absolute path of the native library built from it |

## Operations

An adapter lists what it can do in `ifc_bench/engines.py`. Leave an operation out
rather than returning partial or made-up data.

### `data <file> [--rows]`

```json
{"ok": true, "schema": "IFC4", "count": 19,
 "types": {"IFCWALL": 1},
 "products": [[20, "IFCWALL", "2Ab$4Ad...", "Wall"]],
 "rows": {"20": ["IFCWALL", [["s", "2Ab$4Ad..."], ["#", 5], null]]}}
```

`products` is every `IfcProduct`, subtypes included: ExpressID, type in capitals,
GlobalId, Name (`null` when omitted). `rows` is only sent with `--rows` and covers
every attribute of every entity, in schema order:

| Value | Encoding |
|---|---|
| omitted or derived | `null` |
| integer, real | `["i", 7]`, `["r", "0.1"]` (shortest round-trip text) |
| string, enum | `["s", "text"]` |
| boolean, logical | `["b", true]`, `["b", false]`, `["b", null]` for unknown |
| reference | `["#", 42]` |
| list | `["l", [...]]` |
| typed value | `["t", "IFCLABEL", [...]]` |
| binary | `["x", "0FF"]` as written in the file |
| reading it failed | `["!", "KeyError"]` |

Report what the library returns. If it returns a boolean as the string `T`, send
`["s", "T"]`; `differences.toml` is where conventions are reconciled.

### `geometry <file>`

World coordinates, **metres, Z up**, openings subtracted, default tessellation.

```json
{"ok": true, "ms": 12.5,
 "products": {"20": {"type": "IFCWALL", "triangles": 12, "volume": 1.5,
                     "min": [0, 0, 0], "max": [3, 0.3, 2]}},
 "flagged": [31], "flagged_truncated": false}
```

`volume` is the signed volume about one point near the product, summed over all its
meshes; a closed product may arrive as several open meshes. A reflected placement
must not turn a volume negative. `min` and `max` cover vertices used by triangles. `flagged` lists products
the library itself reported as partial, failed or skipped (`null` if it has
no complete list).

If the library can move a model that lies far from the origin while it works, let it,
and still return world coordinates.

The slopifc bindings are also compared with each other, exactly, and their own defaults
for sampling curves differ. So every slopifc adapter asks for the same sampling, the
Python default: a chord error of 0.5 mm and at most 0.35 radians per segment.

### `time <file> --what open|extract|geometry --warm <small file>`

First run the named operation once on the warm-up file, untimed, so that loading and
compiling the library's own code stays out of the result. Then read the file into
memory and time, with a monotonic clock, everything from those bytes to the result.
Libraries do different parts of the work while opening, so `extract` and `geometry`
**include opening**; only then do all engines time the same thing.

```json
{"ok": true, "ms": 12.5, "items": 34268}
```

| `--what` | From the file to | `items` |
|---|---|---|
| `open` | bytes to a usable model (the path, if the library only takes paths) | entity count |
| `extract` | type, GlobalId and Name of every `IfcProduct`, as host-language strings | products |
| `geometry` | triangles for every product, readable by the host language | products with triangles, except openings and spaces |

Use the fastest approach the library documents for that job. If it can move a model
that lies far from the origin, let it: that is how a viewer would call it. Peak
memory is measured from outside the process.

### `save <file> --out <path>`

Open, save unchanged, exit. `{"ok": true}`

### `ids <file> --ids <path>`

```json
{"ok": true, "specifications": ["pass", "fail", "skipped"]}
```

In document order. Use `skipped` when the library chose not to evaluate a
specification. If the IDS itself is rejected, return `{"ok": false, "invalid": true, "error": "..."}`.
