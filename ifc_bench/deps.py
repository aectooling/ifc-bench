"""Install the other engines, at the versions pinned under adapters/."""
from __future__ import annotations

import os

from .engines import ADAPTERS, XBIM
from .source import run, tool


def install() -> None:
    run([tool("bun"), "install", "--frozen-lockfile"], ADAPTERS / "node")
    project = ADAPTERS / "xbim"
    sources = (project / "xbim.csproj", project / "Program.cs")
    if os.name == "nt" and not (XBIM.is_file() and XBIM.stat().st_mtime > max(s.stat().st_mtime for s in sources)):
        run([tool("dotnet"), "build", "-c", "Release", "--nologo", "-v", "q"], project)
