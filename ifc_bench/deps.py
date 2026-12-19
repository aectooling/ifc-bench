"""Install the other engines, at the versions pinned under adapters/."""
from __future__ import annotations

from .engines import ADAPTERS, ENGINES
from .source import run, tool


def install(args) -> None:
    named = [getattr(args, option, None) for option in ("engines", "reader", "reference")]
    wanted = {name for names in named if names for name in names.split(",")} if args.engines else set(ENGINES)
    if wanted & {"web-ifc", "ifc-lite"}:
        run([tool("bun"), "install", "--frozen-lockfile"], ADAPTERS / "node")
    if "xbim" in wanted & set(ENGINES):
        run([tool("dotnet"), "build", "-c", "Release", "--nologo", "-v", "q"], ADAPTERS / "xbim")
