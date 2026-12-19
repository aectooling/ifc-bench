"""Download the pinned corpora and list their files."""
from __future__ import annotations

import os
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / ".cache" / "corpora"


@dataclass(frozen=True)
class Corpus:
    name: str
    repo: str
    commit: str
    paths: tuple[str, ...]
    licence: str
    about: str

    @property
    def folder(self) -> Path:
        return FOLDER / self.name


@dataclass(frozen=True)
class Model:
    corpus: str
    name: str  # path inside the corpus, with forward slashes
    path: Path
    size: int


def load() -> dict[str, Corpus]:
    table = tomllib.loads((ROOT / "corpora.toml").read_text(encoding="utf-8"))
    return {name: Corpus(name=name, **{**entry, "paths": tuple(entry["paths"])}) for name, entry in table.items()}


def fetch(corpus: Corpus) -> None:
    """Sparse checkout of one commit. Git itself verifies the content against the commit id."""
    folder = corpus.folder
    marker = folder / ".git" / "ifc-bench-complete"
    if marker.is_file() and marker.read_text() == corpus.commit:
        return
    print(f"fetching {corpus.name} ({corpus.licence})", flush=True)
    folder.mkdir(parents=True, exist_ok=True)

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=folder, check=True)

    if not (folder / ".git").is_dir():
        git("init", "--quiet")
        git("remote", "add", "origin", corpus.repo)
    git("config", "core.longpaths", "true")
    git("config", "core.autocrlf", "false")  # the bytes must match the publisher's
    git("sparse-checkout", "set", "--no-cone", *corpus.paths)
    git("fetch", "--quiet", "--depth=1", "--filter=blob:none", "origin", corpus.commit)
    git("checkout", "--quiet", "--force", "--detach", "FETCH_HEAD")
    marker.write_text(corpus.commit)


def models(names: str | None = None, match: str | None = None, max_mb: float | None = None, suffix: str = ".ifc") -> list[Model]:
    """Files of the named corpora (all by default), in a stable order. Fetches what is missing."""
    corpora = load()
    wanted = names.split(",") if names else list(corpora)
    found = []
    for name in wanted:
        if name not in corpora:
            raise SystemExit(f"unknown corpus {name!r}; choose from {', '.join(corpora)}")
        fetch(corpora[name])
        base = Path("\\\\?\\" + str(corpora[name].folder)) if os.name == "nt" else corpora[name].folder
        for path in sorted(base.rglob("*")):
            if path.suffix.lower() != suffix or not path.is_file():
                continue
            relative = path.relative_to(base).as_posix()
            size = path.stat().st_size
            if (match and match.lower() not in relative.lower()) or (max_mb and size > max_mb * 1e6):
                continue
            found.append(Model(name, relative, path, size))
    if not found:
        raise SystemExit("no models match")
    return found
