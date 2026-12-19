"""The engines and slopifc bindings the bench can drive, what each supports and which version it is."""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

ADAPTERS = Path(__file__).resolve().parents[1] / "adapters"
XBIM = ADAPTERS / "xbim/bin/Release/net8.0/win-x64/xbim.dll"


@dataclass(frozen=True)
class Engine:
    name: str
    command: tuple[str, ...]
    operations: frozenset[str]  # docs/protocol.md, plus "rows", "origin" and "time:<what>"
    binding: str | None = None  # the slopifc binding to build; None for other engines
    label: str = "slopifc"  # on the results site, which only compares engines of one language
    language: str = "Python"


def _python(script: str) -> tuple[str, ...]:
    return (sys.executable, str(ADAPTERS / "python" / script))


def _node(script: str) -> tuple[str, ...]:
    return ("node", "--max-old-space-size=12000", str(ADAPTERS / "node" / script))


def _ops(text: str) -> frozenset[str]:
    return frozenset(text.split())


ENGINES: dict[str, Engine] = {e.name: e for e in (
    Engine("slopifc-python", _python("slopifc_python.py"),
           _ops("data rows geometry origin time:open time:extract time:geometry save ids"), "python"),
    Engine("slopifc-native", _python("slopifc_native.py"),
           _ops("data rows geometry origin time:open time:extract time:geometry save"), "native", language="Native"),
    Engine("slopifc-cli", _python("slopifc_cli.py"), _ops("data geometry save"), "cli", language="Command line"),
    Engine("slopifc-wasm", _node("slopifc_wasm.mjs"),
           _ops("data rows geometry origin time:open time:extract time:geometry save ids"), "wasm", language="WebAssembly"),
    Engine("slopifc-dotnet", ("dotnet", str(ADAPTERS / "dotnet/bin/Release/net8.0/bench.dll")),
           _ops("data rows geometry origin time:open time:extract time:geometry save ids"), "dotnet", language=".NET"),
    Engine("ifcopenshell", _python("ifcopenshell_adapter.py"),
           _ops("data rows geometry time:open time:extract time:geometry save ids"), label="IfcOpenShell"),
    Engine("web-ifc", _node("web_ifc.mjs"), _ops("data rows geometry time:open time:extract time:geometry save"),
           label="web-ifc", language="WebAssembly"),
    Engine("ifc-lite", _node("ifc_lite.mjs"), _ops("data geometry time:open time:extract time:geometry save"),
           label="ifc-lite", language="WebAssembly"),
    Engine("xbim", ("dotnet", str(XBIM)), _ops("data rows geometry time:open time:extract time:geometry save"),
           label="xBIM", language=".NET"),
)}
if os.name != "nt":
    del ENGINES["xbim"]  # its geometry engine is Windows only


def select(names: str | None, needs: str) -> list[Engine]:
    """Engines named in a comma-separated list that support `needs`; all of them when no list is given."""
    if names is None:
        return [e for e in ENGINES.values() if needs in e.operations]
    chosen = []
    for name in names.split(","):
        if name not in ENGINES:
            raise SystemExit(f"unknown engine {name!r}; choose from {', '.join(ENGINES)}")
        if needs not in ENGINES[name].operations:
            raise SystemExit(f"{name} does not support {needs}")
        chosen.append(ENGINES[name])
    return chosen


def versions() -> dict[str, str]:
    """The installed version of every engine that isn't slopifc. An engine that isn't installed is left out."""
    found = {"ifcopenshell": metadata.version("ifcopenshell")}
    modules = ADAPTERS / "node/node_modules"
    if modules.is_dir():
        def package(name: str) -> str:
            return json.loads((modules / name / "package.json").read_text(encoding="utf-8"))["version"]

        found["web-ifc"] = package("web-ifc")
        found["ifc-lite"] = ", ".join(f"{part} {package(f'@ifc-lite/{part}')}" for part in ("parser", "geometry", "export"))
    if "xbim" in ENGINES:
        project = (ADAPTERS / "xbim/xbim.csproj").read_text(encoding="utf-8")
        found["xbim"] = ", ".join(f"{name} {number}" for name, number in re.findall(r'"Xbim\.(\w+)" Version="([^"]+)"', project))
    return found
