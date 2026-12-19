"""Find, build and identify the slopifc checkout under test.

Nothing is installed from a registry: every binding is loaded from this build.
"""
from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache"
REPO_URL = "https://github.com/aectooling/slopifc"
BINDINGS = ("cli", "native", "python", "dotnet", "wasm")


class SourceError(RuntimeError):
    """The checkout can't be used; the message says what to do."""


def run(command: list[str], cwd: Path, env: dict[str, str] | None = None) -> None:
    print("+ " + " ".join(command), flush=True)
    result = subprocess.run(command, cwd=cwd, env=env)
    if result.returncode:
        raise SourceError(f"failed with exit code {result.returncode}: {' '.join(command)}")


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def resolve(spec: str | None) -> Path:
    """`None`: latest origin/main. A folder: that folder as it is now. Otherwise a commit, tag or branch."""
    if spec and Path(spec).is_dir():
        path = Path(spec).resolve()
        if not (path / "build.zig.zon").is_file():
            raise SourceError(f"{path} is not a slopifc checkout (no build.zig.zon)")
        return path
    if spec and (Path(spec).is_absolute() or spec.startswith(".")):
        raise SourceError(f"no such folder: {spec}")
    clone = CACHE / "slopifc"
    if not clone.is_dir():
        CACHE.mkdir(exist_ok=True)
        run(["git", "clone", "--quiet", REPO_URL, str(clone)], cwd=CACHE)
    run(["git", "fetch", "--quiet", "--tags", "origin"], cwd=clone)
    wanted = spec or "main"
    for name in (f"origin/{wanted}", wanted):
        found = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}"], cwd=clone, capture_output=True, text=True)
        if found.returncode == 0:
            run(["git", "checkout", "--quiet", "--detach", "--force", found.stdout.strip()], cwd=clone)
            return clone
    raise SourceError(f"{wanted!r} is neither a folder nor a commit, tag or branch of {REPO_URL}")


def tree_id(path: Path) -> str:
    """Hash of the commit plus any uncommitted change, so a stale build is noticed."""
    digest = hashlib.sha256(git("rev-parse", "HEAD", cwd=path).encode())
    digest.update(subprocess.run(["git", "diff", "HEAD", "--binary"], cwd=path, check=True, capture_output=True).stdout)
    for name in git("ls-files", "--others", "--exclude-standard", cwd=path).splitlines():
        digest.update(name.encode())
        digest.update((path / name).read_bytes())
    return digest.hexdigest()[:16]


def identity(path: Path) -> dict[str, object]:
    version = re.search(r'\.version\s*=\s*"([^"]+)"', (path / "build.zig.zon").read_text(encoding="utf-8"))
    return {
        "version": version and version.group(1),
        "commit": git("rev-parse", "HEAD", cwd=path),
        "committed": git("show", "-s", "--format=%cI", "HEAD", cwd=path),
        "dirty": bool(git("status", "--porcelain", cwd=path)),
        "tree": tree_id(path),
    }


def rid() -> str:
    system = {"Windows": "win", "Darwin": "osx", "Linux": "linux"}[platform.system()]
    return f"{system}-{'arm64' if platform.machine().lower() in ('arm64', 'aarch64') else 'x64'}"


def native_library(path: Path) -> Path:
    name = {"win": "slopifc_native.dll", "osx": "libslopifc_native.dylib"}.get(rid().split("-")[0], "libslopifc_native.so")
    return path / "packages/dotnet/SlopIfc/runtimes" / rid() / "native" / name


def cli_binary(path: Path) -> Path:
    return path / "zig-out/bin" / ("zigcconvert.exe" if os.name == "nt" else "zigcconvert")


def find_zig(path: Path) -> Path:
    wanted = re.search(r'minimum_zig_version\s*=\s*"([^"]+)"', (path / "build.zig.zon").read_text(encoding="utf-8"))
    zig = shutil.which(os.environ.get("ZIG") or "zig")
    if not zig:
        raise SourceError("zig not found; install it or set ZIG to its full path")
    found = subprocess.run([zig, "version"], capture_output=True, text=True, check=True).stdout.strip()
    if wanted and found != wanted.group(1):
        raise SourceError(f"slopifc needs Zig {wanted.group(1)} but {zig} is {found}; set ZIG to the right one")
    return Path(zig)


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise SourceError(f"{name} not found on PATH")
    return found


@dataclass(frozen=True)
class Build:
    path: Path
    info: dict[str, object]

    def env(self) -> dict[str, str]:
        return {**os.environ, "SLOPIFC_DIR": str(self.path), "SLOPIFC_NATIVE": str(native_library(self.path)), "PYTHONUTF8": "1"}


def build(path: Path, bindings: tuple[str, ...] = BINDINGS) -> Build:
    """Build the bindings, always the optimized profile. The build tools themselves skip what is up to date."""
    info = identity(path)
    if bindings:
        zig = find_zig(path)
        z = str(zig)
        env = {**os.environ, "ZIG": z, "PATH": str(zig.parent) + os.pathsep + os.environ["PATH"]}
        if "cli" in bindings:
            run([z, "build", "-Doptimize=fast"], path, env)
        if "python" in bindings:
            run([z, "build", "python", "-Doptimize=fast"], path, env)
        if "native" in bindings or "dotnet" in bindings:
            build_native(path, env)
        if "dotnet" in bindings:
            build_dotnet(path, env)
        if "wasm" in bindings:
            build_wasm(path, env, z)
    return Build(path, info)


def build_native(path: Path, env: dict[str, str]) -> None:
    run([sys.executable, "scripts/build-dotnet-package", "--rid", rid(), "--native-only"], path, env)


def build_dotnet(path: Path, env: dict[str, str]) -> None:
    run([tool("dotnet"), "build", str(ROOT / "adapters/dotnet"), "-c", "Release", "--nologo", "-v", "q",
         f"-p:SlopIfcDir={path}"], ROOT, env)


def build_wasm(path: Path, env: dict[str, str], zig: str) -> None:
    run([zig, "build", "wasm", "-Dwasm-optimize=fast"], path, env)
    package = path / "packages/wasm"
    run([tool("bun"), "install", "--frozen-lockfile"], package, env)
    run([tool("bun"), "run", "build"], package, {**env, "SLOPIFC_SKIP_ZIG_BUILD": "1"})
