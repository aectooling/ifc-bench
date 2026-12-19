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
    spec = spec or os.environ.get("SLOPIFC_DIR")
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
    return {
        "commit": git("rev-parse", "HEAD", cwd=path),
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
    zig = os.environ.get("ZIG") or shutil.which("zig")
    if not zig:
        raise SourceError("zig not found; install it or set ZIG to its path")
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


def stamp_file(path: Path, binding: str) -> Path:
    key = hashlib.sha256(str(path).encode()).hexdigest()[:12]
    if binding == "dotnet":  # its output is in adapters/dotnet, one for all checkouts
        key = "shared"
    return CACHE / "builds" / key / binding


def stamp_text(info: dict[str, object], binding: str) -> str:
    if binding != "dotnet":
        return str(info["tree"])
    sources = b"".join((ROOT / "adapters/dotnet" / name).read_bytes() for name in ("bench.csproj", "Program.cs"))
    return f"{info['tree']} {hashlib.sha256(sources).hexdigest()[:16]}"


def build(path: Path, bindings: tuple[str, ...] = BINDINGS, force: bool = False) -> Build:
    """Build the bindings that don't match the current tree. Always the optimized profile."""
    info = identity(path)
    stale = [b for b in bindings if force or not stamp_file(path, b).is_file() or stamp_file(path, b).read_text() != stamp_text(info, b)]
    if stale:
        zig = find_zig(path)
        env = {**os.environ, "ZIG": str(zig), "PATH": str(zig.parent) + os.pathsep + os.environ["PATH"]}
        z = str(zig)
        steps = {
            "cli": lambda: run([z, "build", "-Doptimize=fast"], path, env),
            "python": lambda: run([z, "build", "python", "-Doptimize=fast"], path, env),
            "native": lambda: build_native(path, env),
            "dotnet": lambda: build_dotnet(path, env, "native" in stale),
            "wasm": lambda: build_wasm(path, env, z),
        }
        for binding in BINDINGS:
            if binding in stale:
                steps[binding]()
                stamp = stamp_file(path, binding)
                stamp.parent.mkdir(parents=True, exist_ok=True)
                stamp.write_text(stamp_text(info, binding))
    return Build(path, info)


def build_native(path: Path, env: dict[str, str]) -> None:
    import sys
    run([sys.executable, "scripts/build-dotnet-package", "--rid", rid(), "--native-only"], path, env)


def build_dotnet(path: Path, env: dict[str, str], native_done: bool) -> None:
    if not native_done:
        build_native(path, env)
    run([tool("dotnet"), "build", str(ROOT / "adapters/dotnet"), "-c", "Release", "--nologo", "-v", "q",
         f"-p:SlopIfcDir={path}"], ROOT, env)


def build_wasm(path: Path, env: dict[str, str], zig: str) -> None:
    run([zig, "build", "wasm", "-Dwasm-optimize=fast"], path, env)
    package = path / "packages/wasm"
    run([tool("bun"), "install", "--frozen-lockfile"], package, env)
    run([tool("bun"), "run", "build"], package, {**env, "SLOPIFC_SKIP_ZIG_BUILD": "1"})
