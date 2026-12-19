"""Command line entry point: `uv run bench <command>`."""
from __future__ import annotations

import argparse
import sys
from importlib import import_module

from . import corpus, deps, source

# Each module offers add_arguments(parser) and main(args, build) -> exit code.
COMMANDS = {
    "data": ("agree_data", "compare schema, entities and attribute values"),
    "geometry": ("agree_geometry", "compare bounding boxes and volumes per product"),
    "ids": ("ids", "check IDS verdicts against the buildingSMART test cases"),
    "roundtrip": ("roundtrip", "save a model and read it back with another engine"),
    "speed": ("speed", "time open, extract and geometry, and record peak memory"),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench", description="Compare slopifc with other IFC engines, always from source.")
    parser.add_argument("--slopifc", metavar="FOLDER|COMMIT", help="slopifc to test; default: the latest origin/main")
    sub = parser.add_subparsers(dest="command", required=True)
    build_command = sub.add_parser("build", help="build the slopifc bindings")
    build_command.add_argument("--only", help=f"comma-separated: {','.join(source.BINDINGS)}")
    fetch_command = sub.add_parser("fetch", help="download the pinned models")
    fetch_command.add_argument("names", nargs="*", help="corpus names; default: all")
    sub.add_parser("report", help="write results/report.html from the latest results")
    sub.add_parser("publish", help="add the latest results to the results site")
    for name, (module, about) in COMMANDS.items():
        import_module(f".{module}", __package__).add_arguments(sub.add_parser(name, help=about))
    args = parser.parse_args(argv)

    try:
        if args.command == "fetch":
            known = corpus.load()
            for name in args.names or known:
                if name not in known:
                    parser.error(f"unknown corpus {name!r}; choose from {', '.join(known)}")
                corpus.fetch(known[name])
            return 0
        if args.command in ("report", "publish"):
            return import_module(f".{args.command}", __package__).main()
        path = source.resolve(args.slopifc)
        if args.command == "build":
            wanted = tuple(args.only.split(",")) if args.only else source.BINDINGS
            if unknown := set(wanted) - set(source.BINDINGS):
                parser.error(f"unknown binding: {', '.join(sorted(unknown))}")
            build = source.build(path, wanted)
            print(f"ready: {build.path} at {build.info['commit']}{' with uncommitted changes' if build.info['dirty'] else ''}")
            return 0
        deps.install(args)
        module = import_module(f".{COMMANDS[args.command][0]}", __package__)
        return module.main(args, path)
    except (source.SourceError, SystemExit) as error:
        if isinstance(error, SystemExit) and not isinstance(error.code, str):
            raise
        print(f"error: {error}", file=sys.stderr)
        return 2  # 1 is kept for a failed check


if __name__ == "__main__":
    raise SystemExit(main())
