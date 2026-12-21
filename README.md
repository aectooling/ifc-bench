# ifc-bench

Checks that [slopifc](https://github.com/aectooling/slopifc) and other IFC engines
read the same thing from the same file, and measures how each slopifc binding
performs.

slopifc is always built from source, by default from the latest `main`. Nothing has
to be published first. The other engines are their released packages at pinned
versions.

## Run it

You need [uv](https://docs.astral.sh/uv/), git, Node 22+, [Bun](https://bun.sh), the
.NET SDK 8+ and the Zig version slopifc asks for. If that Zig is not the one on
`PATH`, set `ZIG` to its full path.

```bash
git clone https://github.com/aectooling/ifc-bench
cd ifc-bench
uv sync

uv run bench fetch       # download the models, about 700 MB
uv run bench build       # clone slopifc and build its bindings, several minutes the first time
uv run bench ids         # any command below; this one takes about a minute
uv run bench report      # results/report.html from the latest results
uv run bench publish     # add the latest results to the results site
```

| Command | Question it answers |
|---|---|
| `data` | Do the engines return the same schema, entities and attribute values? |
| `geometry` | Does every product have the same bounding box and volume? |
| `ids` | Are the IDS verdicts those the buildingSMART test cases expect? |
| `roundtrip` | Does saving a model unchanged keep every entity and attribute, according to another engine? |
| `speed` | How long do open, extract and geometry take, and how much memory? |

Each command writes `results/<command>.json`. It exits with 1 when slopifc fails the
check, which today it does for `data`, `geometry` and `ids`, and with 2 when the bench
itself can't run. A full `data` or `geometry` run takes from half an hour to hours, so
narrow it down while working:

```bash
uv run bench geometry --match duplex --engines slopifc-python,ifcopenshell,web-ifc
uv run bench data --corpus web-ifc-models --max-mb 15
uv run bench speed --models duplex
```

`--help` lists the options of each command.

### Which slopifc

```bash
uv run bench data                             # latest origin/main
uv run bench --slopifc ../slopifc data        # a local folder, uncommitted changes included
uv run bench --slopifc 9332fdb data           # any commit
```

Every command builds the bindings it needs first, which takes seconds when nothing
changed. Every result records the commit and whether the folder had uncommitted changes.

## Engines

| Name | Runs through | data | geometry | ids | save | speed |
|---|---|:-:|:-:|:-:|:-:|:-:|
| `slopifc-cli` | `zigcconvert`, JSON and OBJ | partly | yes | | yes | |
| `slopifc-native` | C ABI | yes | yes | | yes | yes |
| `slopifc-python` | Python binding | yes | yes | yes | yes | yes |
| `slopifc-dotnet` | .NET binding | yes | yes | yes | yes | yes |
| `slopifc-wasm` | WebAssembly binding, in Node | yes | yes | yes | yes | yes |
| `ifcopenshell` | Python, with IfcTester for IDS | yes | yes | yes | yes | yes |
| `web-ifc` | WebAssembly in Node, one thread | yes | yes | | yes | yes |
| `ifc-lite` | WebAssembly in Node | partly | yes | | yes | yes |
| `xbim` | .NET, Windows only | yes | yes | | yes | yes |

"Partly" means entities and products are compared, but not every attribute value.

IfcOpenShell and xBIM let the caller choose the number of threads, so both are timed
with one thread and with eight. xBIM sometimes crashes with several threads, and then
its row says so. It runs its default V5 geometry engine, which stops at
the first shape it can't build in a few files; its newer V6 engine opens most of those.
ifc-lite documents its triangle winding as unreliable, so some of its volumes are too
small.

Each slopifc binding is tested separately because each is what some user actually
calls. In the geometry comparison they still count as one opinion, not five.

## How results are judged

**Data.** Every attribute of every entity is compared by ExpressID. Engines differ in
harmless ways, for example `"T"` against `true`. Those are listed with a reason in
[`differences.toml`](./differences.toml) and counted in every report. What slopifc gets
wrong is never listed there, so it fails until it is fixed.

**Geometry.** No engine is treated as the right answer. slopifc, IfcOpenShell,
web-ifc, ifc-lite and xBIM have one vote each per product, so a difference shows which
engine stands alone. A majority is evidence, not proof. The slopifc bindings must also
give each other the same triangles, so all of them are asked for the same curve sampling
(the Python default), not each binding's own.

**IDS.** The expected verdict comes from the buildingSMART test suite itself.

**Speed.** Every operation is timed from the file on, because engines do different
parts of the work while opening. Every sample is a new process, engines take turns in
a shuffled order, and peak memory is measured in a separate run. An engine that fails
or returns nothing is shown as not comparable, not as fast. Run it on a quiet machine:
the report says when the machine was busy.

A time for less work is not a faster time. So the results site ranks times only when the
engines found the same number of products, and only within one language.

## Results site

[`site/`](./site) is a static [Astro](https://astro.build) site. Every page is built from
the runs in `site/src/data/runs`, one small file per run.

```bash
uv run bench publish     # needs a complete run of all five commands on one slopifc commit
cd site && bun install && bun run dev
```

Commit the new file and push to `main`: the host rebuilds the site. On Vercel, set the
root directory to `site`. A new engine appears by itself once `ifc_bench/engines.py` gives
its label and language. `site/scripts` draws the font and the house.

## Models

Models are downloaded from their publishers at the commits pinned in
[`corpora.toml`](./corpora.toml) and are not redistributed here. Their licences are
listed there and are not the licence of this repository.

## Add an engine

Write one small program that follows [`docs/protocol.md`](./docs/protocol.md), then
list it with what it supports in [`ifc_bench/engines.py`](./ifc_bench/engines.py).

```bash
uv run pytest            # tests of the bench itself
```

## Licence

[MIT](./LICENSE) for the code in this repository.
