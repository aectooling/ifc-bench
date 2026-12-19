"""`bench speed`: time open, extract and geometry per engine, and record peak memory.

Every sample is a fresh process, one at a time. Timed samples and memory runs are
separate, so that watching a process never disturbs a timing.

results/speed.json holds, next to the fields every result has (see run.write_result):

    complete, failed          false when narrowed; true when a slopifc row failed
    settings: {repeat, seed, timeout_s, warm}
    load:     {cpu_percent, busy}         the machine just before the first sample
    models:   [{
      name, corpus, bytes, sha256,        corpus is null for --file
      same_items: {open, extract, geometry}
                                          false when comparable rows report different item
                                          counts, so their times cover different work
      rows: [{
        engine, what,
        threads,                          the number asked for; null when the bench doesn't set it
        comparable, reason,               reason is null when comparable, otherwise text
        items,                            null unless comparable
        ms: {median, min, max, count},    null unless comparable
        samples: [{round, position, ...}],  in the order they ran (position is the place in the
                                          shuffled round), each with the adapter's own result:
                                          {ok, ms, items} or {ok: false, error, ...}
        memory: {peak_bytes, baseline_bytes, increase_bytes, cores_busy} or {error}
                                          null when the row isn't comparable
      }]
    }]

A row stops at its first failed sample. `items` depends on `what`: entities
or products (docs/protocol.md). Memory is one run per row:
`peak_bytes` sums the peak of each process the adapter started, `baseline_bytes` is
the same for that adapter opening only the warm-up file, and `increase_bytes` is the
difference. The peak covers the whole process, so `extract` and `geometry` include
open. `cores_busy` is CPU time over wall time of that run, start-up included; well
above 1 means the engine used several threads, 1 doesn't prove that it didn't.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import random
import re
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

from . import corpus, run, source
from .agree import is_slopifc
from .engines import ENGINES, Engine

WHAT = ("open", "extract", "geometry")
CORPUS = "web-ifc-models"
MODELS = ("AC20-FZK-Haus", "dental_clinic", "schependomlaan", "ISSUE_098")  # 2.6, 13, 49 and 73 MB; the last is far from the origin
# The same small building in each schema. Some engines load code per schema, so the warm-up must match the model.
WARM = {"IFC2X3": "IFC 2.3.0.1", "IFC4X3": "IFC 4.3.2.0", "IFC4": "IFC 4.0.2.1"}
WARM_FILE = "/Simple-Scene/Building-Architecture.ifc"
THREADED = ("ifcopenshell", "xbim")  # adapters whose geometry obeys IFC_BENCH_THREADS
SEED = 20261219
BUSY_PERCENT = 20
MULTITHREADED = 1.5  # cores_busy from which the table says so


@dataclass(frozen=True)
class Job:
    engine: Engine
    what: str
    threads: int | None = None

    @property
    def label(self) -> str:
        if self.threads is None:
            return self.engine.name
        return f"{self.engine.name} [{self.threads} thread{'s' if self.threads > 1 else ''}]"


def add_arguments(parser):
    parser.add_argument("--engines", help="comma-separated; default: all that can be timed")
    parser.add_argument("--what", help=f"comma-separated: {','.join(WHAT)}; default: all")
    parser.add_argument("--models", default=",".join(MODELS),
                        help=f"comma-separated parts of file names in {CORPUS}, or '' for none; default: %(default)s")
    parser.add_argument("--file", type=Path, action="append", default=[], help="also time this IFC file; may be repeated")
    parser.add_argument("--repeat", type=int, default=5, help="timed samples per engine; default: %(default)s")
    parser.add_argument("--timeout", type=float, default=600, help="seconds per process; default: %(default)s")
    parser.add_argument("--threads", default=f"1,{min(8, os.cpu_count() or 1)}",  # more make xBIM 6.3 crash more often
                        help=f"one geometry row per number, for {' and '.join(THREADED)}; default: %(default)s")


def plan(engines: str | None, what: str | None, threads: tuple[int, ...] = (1,)) -> list[Job]:
    """One job per row of the table, grouped by operation."""
    operations = what.split(",") if what else list(WHAT)
    if unknown := set(operations) - set(WHAT):
        raise SystemExit(f"unknown operation: {', '.join(sorted(unknown))}; choose from {', '.join(WHAT)}")
    names = engines.split(",") if engines else list(ENGINES)
    if unknown := set(names) - set(ENGINES):
        raise SystemExit(f"unknown engine: {', '.join(sorted(unknown))}; choose from {', '.join(ENGINES)}")
    jobs = []
    for operation in operations:
        for name in names:
            if f"time:{operation}" not in ENGINES[name].operations:
                continue
            if operation == "geometry" and name in THREADED:
                jobs += [Job(ENGINES[name], operation, count) for count in threads]
            else:
                jobs.append(Job(ENGINES[name], operation))
    if not jobs:
        raise SystemExit("none of the chosen engines supports the chosen operations")
    return jobs


def rounds(jobs: list[Job], repeat: int, seed: int = SEED) -> list[list[Job]]:
    """Every job once per round, in a new order each round, the same orders on every run."""
    generator = random.Random(seed)
    return [generator.sample(jobs, len(jobs)) for _ in range(repeat)]


def judge(samples: list[dict]) -> str | None:
    """Why these samples can't stand next to another engine's, or None when they can."""
    if not samples:
        return "not run"
    for sample in samples:
        if not sample["ok"]:
            return f"failed: {sample.get('error', 'no reason given')}"
    items = {sample.get("items") for sample in samples}
    if None in items:
        return "no item count"
    if 0 in items:
        return "returned nothing"
    if len(items) > 1:
        return f"item count changed between samples: {', '.join(map(str, sorted(items)))}"
    return None


def summarise(samples: list[dict]) -> dict:
    times = [sample["ms"] for sample in samples]
    return {"median": statistics.median(times), "min": min(times), "max": max(times), "count": len(times)}


def row(job: Job, samples: list[dict], memory: dict | None = None) -> dict:
    reason = judge(samples)
    return {"engine": job.engine.name, "what": job.what, "threads": job.threads,
            "comparable": reason is None, "reason": reason,
            "items": samples[0]["items"] if reason is None else None,
            "ms": summarise(samples) if reason is None else None,
            "samples": samples, "memory": memory}


def same_items(rows: list[dict]) -> dict[str, bool]:
    counts: dict[str, set[int]] = {}
    for entry in rows:
        counts.setdefault(entry["what"], set())
        if entry["comparable"]:
            counts[entry["what"]].add(entry["items"])
    return {what: len(found) <= 1 for what, found in counts.items()}


def watch(engine: Engine, build: source.Build, file: Path, what: str, warm: Path, timeout: float) -> dict:
    """One untimed run: the adapter's result plus the peak memory and CPU time of its process tree.

    Windows keeps a peak per process that can still be read after it exits, so polling only
    has to find each process. Elsewhere the largest resident size seen counts.
    """
    command = [*engine.command, "time", run.long_path(file), "--what", what, "--warm", run.long_path(warm)]
    peaks: dict[int, int] = {}
    handles: dict[int, int] = {}
    cpu: dict[int, float] = {}
    started = time.perf_counter()
    process = run.start(command, build)
    try:
        root = psutil.Process(process.pid)
    except psutil.NoSuchProcess:
        root = None
    while True:
        try:
            stdout, stderr = process.communicate(timeout=0.005)
            break
        except subprocess.TimeoutExpired:
            members = tree(root)
        for member in members:
            try:
                with member.oneshot():
                    memory, times = member.memory_info(), member.cpu_times()
            except psutil.Error:
                continue
            peaks[member.pid] = max(peaks.get(member.pid, 0), getattr(memory, "peak_wset", memory.rss))
            if os.name == "nt" and member.pid not in handles:
                handles[member.pid] = open_handle(member.pid)
            cpu[member.pid] = times.user + times.system
        if time.perf_counter() - started > timeout:
            run.kill(process)
            return {"ok": False, "error": f"timeout after {timeout:g} s", "timeout": True}
    wall = time.perf_counter() - started
    for pid, handle in handles.items():
        peaks[pid] = max(peaks[pid], final_peak(handle))
    return {**run.parse_result(stdout, stderr, process.returncode),
            "peak_bytes": sum(peaks.values()), "cores_busy": round(sum(cpu.values()) / wall, 2)}


def open_handle(pid: int) -> int:
    """Windows only. Holding it keeps the counters of a finished process readable; 0 when that isn't allowed."""
    return kernel32().OpenProcess(0x1000, False, pid) or 0  # PROCESS_QUERY_LIMITED_INFORMATION


def final_peak(handle: int) -> int:
    """Windows only: the peak working set of a process that may have exited. Closes the handle."""
    class Counters(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS
        _fields_ = [("cb", ctypes.c_uint32), ("faults", ctypes.c_uint32), ("peak", ctypes.c_size_t), ("rest", ctypes.c_size_t * 7)]

    counters = Counters(cb=ctypes.sizeof(Counters))
    found = handle and kernel32().K32GetProcessMemoryInfo(ctypes.c_void_p(handle), ctypes.byref(counters), counters.cb)
    if handle:
        kernel32().CloseHandle(ctypes.c_void_p(handle))
    return counters.peak if found else 0


def kernel32():
    library = ctypes.WinDLL("kernel32")
    library.OpenProcess.restype = ctypes.c_void_p
    return library


def tree(root: psutil.Process | None) -> list[psutil.Process]:
    if root is None:
        return []
    try:
        return [root, *root.children(recursive=True)]
    except psutil.Error:
        return [root]


def memory_of(result: dict, baseline: dict) -> dict:
    for name, outcome in (("", result), ("baseline ", baseline)):
        if not outcome["ok"]:
            return {"error": f"{name}failed: {outcome.get('error', 'no reason given')}"}
    return {"peak_bytes": result["peak_bytes"], "baseline_bytes": baseline["peak_bytes"],
            "increase_bytes": result["peak_bytes"] - baseline["peak_bytes"], "cores_busy": result["cores_busy"]}


def table(model: dict) -> str:
    header = ("", "engine", "median ms", "min", "max", "n", "items", "peak MB", "over baseline")
    lines, notes, previous = [header], [], None
    for entry in model["rows"]:
        what = entry["what"] if entry["what"] != previous else ""
        previous = entry["what"]
        label = Job(ENGINES[entry["engine"]], entry["what"], entry["threads"]).label
        if not entry["comparable"]:
            lines.append((what, label, "not comparable", "", "", str(len(entry["samples"])), "", "", ""))
            notes.append(f"{entry['what']}, {label}: {' '.join(entry['reason'].split())}")
            continue
        ms, memory = entry["ms"], entry["memory"] or {}
        peak = [f"{memory[key] / 1e6:,.0f}" if key in memory else "-" for key in ("peak_bytes", "increase_bytes")]
        lines.append((what, label, *(f"{ms[key]:,.1f}" for key in ("median", "min", "max")), str(ms["count"]), f"{entry['items']:,}", *peak))
        if "error" in memory:
            notes.append(f"{entry['what']}, {label}: memory run {' '.join(memory['error'].split())}")
        elif memory.get("cores_busy", 0) >= MULTITHREADED:
            notes.append(f"{entry['what']}, {label}: {memory['cores_busy']:g} cores busy on average over the whole process, runtime threads included")
    for what, same in model["same_items"].items():
        if not same:
            notes.append(f"{what}: item counts differ, so these times cover different work")
    widths = [max(len(line[column]) for line in lines) for column in range(len(header))]
    text = [f"{Path(model['name']).name}  {model['bytes'] / 1e6:.1f} MB"]
    for line in lines:
        cells = [cell.ljust(width) if column < 2 else cell.rjust(width) for column, (cell, width) in enumerate(zip(line, widths))]
        text.append("  " + "  ".join(cells).rstrip())
    return "\n".join(text + [f"  {note}" for note in notes])


def measure(model: corpus.Model, jobs: list[Job], build: source.Build, args, baselines: dict[tuple, dict]) -> dict:
    warm = warm_up(model.path)
    with open(model.path, "rb") as stream:  # also puts the file in the disk cache before anyone is timed
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    samples: dict[Job, list[dict]] = {job: [] for job in jobs}
    for number, order in enumerate(rounds(jobs, args.repeat), 1):
        print(f"{Path(model.name).name}: round {number} of {args.repeat}", file=sys.stderr, flush=True)
        for position, job in enumerate(order, 1):
            if any(not sample["ok"] for sample in samples[job]):
                continue
            set_threads(job)
            result = run.call(job.engine, build, "time", model.path, "--what", job.what, "--warm", run.long_path(warm), timeout=args.timeout)
            samples[job].append({"round": number, "position": position, **result})
    print(f"{Path(model.name).name}: memory", file=sys.stderr, flush=True)
    rows = []
    for job in jobs:
        memory = None
        if judge(samples[job]) is None:
            set_threads(job)
            key = (job.engine.name, warm)
            if key not in baselines:
                baselines[key] = watch(job.engine, build, warm, "open", warm, args.timeout)
            memory = memory_of(watch(job.engine, build, model.path, job.what, warm, args.timeout), baselines[key])
        rows.append(row(job, samples[job], memory))
    return {"name": model.name, "corpus": model.corpus or None, "bytes": model.size, "sha256": digest,
            "same_items": same_items(rows), "rows": rows}


def warm_up(path: Path) -> Path:
    with open(path, "rb") as stream:
        declared = re.search(rb"FILE_SCHEMA\s*\(\s*\(\s*'(\w+)", stream.read(65536), re.IGNORECASE)
    schema = declared[1].decode().upper() if declared else "IFC4"
    folder = next((WARM[name] for name in WARM if schema.startswith(name)), WARM["IFC4"])
    return next(m.path for m in corpus.models("buildingsmart-samples", match=WARM_FILE) if m.name.startswith(folder))


def set_threads(job: Job) -> None:
    os.environ["IFC_BENCH_THREADS"] = str(job.threads or 1)  # Build.env() passes it on


def chosen_models(names: str, files: list[Path]) -> list[corpus.Model]:
    found = {}
    for name in filter(None, names.split(",")):
        found.update({model.path: model for model in corpus.models(CORPUS, match=name)})
    for file in files:
        if not file.is_file():
            raise SystemExit(f"no such file: {file}")
        found[file.resolve()] = corpus.Model("", file.name, file.resolve(), file.stat().st_size)
    if not found:
        raise SystemExit("no models to time")
    return list(found.values())


def main(args, path):
    threads = tuple(dict.fromkeys(int(n) for n in args.threads.split(",")))
    if args.repeat < 1 or min(threads) < 1:
        raise SystemExit("--repeat and --threads must be at least 1")
    jobs = plan(args.engines, args.what, threads)
    models = chosen_models(args.models, args.file)
    build = source.build(path, tuple({job.engine.binding for job in jobs if job.engine.binding}))

    percent = psutil.cpu_percent(interval=1)
    load = {"cpu_percent": percent, "busy": percent > BUSY_PERCENT}
    if load["busy"]:
        print(f"warning: the machine is busy ({percent:.0f}% CPU), so these times are not reliable", file=sys.stderr)

    baselines: dict[tuple, dict] = {}
    results = []
    for model in models:
        results.append(measure(model, jobs, build, args, baselines))
        print("\n" + table(results[-1]) + "\n", flush=True)
    settings = {"repeat": args.repeat, "seed": SEED, "timeout_s": args.timeout, "warm": WARM_FILE.rsplit("/", 1)[1]}
    complete = not (args.engines or args.what or args.file) and args.models == ",".join(MODELS)
    failed = any(is_slopifc(row["engine"]) and not row["comparable"] for model in results for row in model["rows"])
    run.write_result("speed", build, {"complete": complete, "failed": failed, "settings": settings, "load": load, "models": results})
    return int(failed)
