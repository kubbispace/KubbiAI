"""Sandbox SDK CLI for bash scripts: kubbi context | query | read | dashboard.

Prints a compact job summary (id, status, error, record count, and files under ~/jobs);
pass --print for full records or inspect ~/jobs/<id>.json with jq.
"""

import argparse
import json
import sys
from pathlib import Path

import kubbi


def parameters(text: str | None, *, module_input: bool = False):
    """Query parameters are JSON objects; module read inputs follow the target module contract."""
    if not text:
        return {}
    raw = Path(text[1:]).read_text() if text.startswith("@") else text
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        if module_input:
            return raw.strip()
        raise
    if not isinstance(value, dict) and not module_input:
        raise SystemExit("--params must be a JSON object")
    return value


def summary(job: dict) -> dict:
    folder = kubbi.jobs_folder()
    files = [
        str(p) for p in (folder / (job["id"] + ".json"), folder / (job["id"] + ".parquet")) if p.exists()
    ]
    return {
        "id": job["id"],
        "status": job.get("status"),
        "error": job.get("error"),
        "records": len(kubbi.records(job)),
        "query": (job.get("result") or {}).get("query"),
        "files": files,
        **({"notice": job["notice"]} if job.get("notice") else {}),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kubbi", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("context", help="Workspace asset and available query contracts")
    for name, help_text in (
        ("query", "Run a catalog query"),
        ("read", "Run a read-only cluster worker function"),
    ):
        command = commands.add_parser(name, help=help_text)
        if name == "query":
            command.add_argument("tool")
        else:
            command.add_argument("module")
            command.add_argument("function")
        command.add_argument(
            "--params",
            help="JSON object or @file.json"
            + ("" if name == "query" else "; in read, also accepts a JSON list or raw text"),
        )
        command.add_argument("--limit", type=int, default=25)
        command.add_argument("--print", action="store_true", help="Print full records")
    board = commands.add_parser("dashboard", help="Publish a self-contained HTML dashboard beside the chat")
    board.add_argument("file", type=Path)
    board.add_argument("--title", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "context":
            print(json.dumps(kubbi.context(), ensure_ascii=False, indent=2))
            return
        if args.command == "dashboard":
            print(json.dumps(kubbi.dashboard(args.file, args.title), ensure_ascii=False))
            return
        if args.command == "query":
            job = kubbi.query(args.tool, parameters(args.params), limit=args.limit)
        else:
            job = kubbi.read(
                args.module, args.function, parameters(args.params, module_input=True), limit=args.limit
            )
    except (kubbi.Error, json.JSONDecodeError, OSError) as error:
        print("error:", error, file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(kubbi.records(job) if args.print else summary(job), ensure_ascii=False, indent=2))
    if job.get("status") != "succeeded":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
