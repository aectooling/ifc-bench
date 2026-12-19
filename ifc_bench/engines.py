"""The engines and slopifc bindings the bench can drive, and what each supports."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

ADAPTERS = Path(__file__).resolve().parents[1] / "adapters"


@dataclass(frozen=True)
class Engine:
    name: str
    command: tuple[str, ...]
    operations: frozenset[str]  # docs/protocol.md, plus "rows", "origin" and "time:<what>"
    binding: str | None = None  # the slopifc binding to build; None for other engines


def _python(script: str) -> tuple[str, ...]:
    return (sys.executable, str(ADAPTERS / "python" / script))


def _node(script: str) -> tuple[str, ...]:
    return ("node", "--max-old-space-size=12000", str(ADAPTERS / "node" / script))


def _ops(text: str) -> frozenset[str]:
    return frozenset(text.split())


ENGINES: dict[str, Engine] = {e.name: e for e in (
    Engine("slopifc-python", _python("slopifc_python.py"),
           _ops("data rows geometry origin time:open time:extract time:geometry save ids"), "python"),
    Engine("ifcopenshell", _python("ifcopenshell_adapter.py"),
           _ops("data rows geometry time:open time:extract time:geometry save ids")),
)}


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
