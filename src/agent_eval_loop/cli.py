"""agent-eval-loop command line."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from . import store, views
from .errors import Error
from .project import find_project, init_project
from .version import __version__

COUNTED = ("runs", "spans", "scores", "datasets", "experiments")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-eval-loop",
        description="Trace, score and improve LLM agents, on your own machine.",
    )
    parser.add_argument("-v", "--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p_init = sub.add_parser("init", help="create the local project (.agent-eval-loop/)")
    p_init.add_argument("path", nargs="?", default=".", help="project folder (default: current)")
    p_init.add_argument("-n", "--name", help="project name (default: folder name)")

    p_status = sub.add_parser("status", help="show the project and what the database holds")
    p_status.add_argument("path", nargs="?", default=".", help="folder to search from")

    p_serve = sub.add_parser("serve", help="receive OpenTelemetry traces (OTLP/HTTP JSON)")
    p_serve.add_argument("--host", default="127.0.0.1", help="address (default: 127.0.0.1)")
    p_serve.add_argument("--port", type=int, default=4318, help="port (default: 4318)")
    p_serve.add_argument("--no-redact", action="store_true",
                         help="store data without removing personal data and secrets")
    p_serve.add_argument("-C", "--project", default=".", help="project folder")

    p_traces = sub.add_parser("traces", help="list and show recorded runs")
    traces_sub = p_traces.add_subparsers(dest="traces_command", metavar="<ls|show>")
    p_ls = traces_sub.add_parser("ls", help="list the most recent runs")
    p_ls.add_argument("-n", "--limit", type=int, default=20, help="how many (default: 20)")
    p_ls.add_argument("--status", choices=["running", "ok", "error"], help="filter by status")
    p_ls.add_argument("-C", "--project", default=".", help="project folder")
    p_show = traces_sub.add_parser("show", help="show one run as a tree")
    p_show.add_argument("run_id", help="run id (the first characters are enough)")
    p_show.add_argument("--full", action="store_true", help="show full input and output")
    p_show.add_argument("-C", "--project", default=".", help="project folder")
    return parser


def cmd_init(args: argparse.Namespace) -> int:
    project = init_project(Path(args.path), name=args.name)
    print(f"Created project “{project.name}” in {project.dir}")
    print("The folder stays out of git: traces can hold personal data.")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    project = find_project(Path(args.path))
    conn = project.connect()
    try:
        version = store.schema_version(conn)
        totals = store.counts(conn)
    finally:
        conn.close()
    print(f"Project: {project.name} ({project.id})")
    print(f"Folder:  {project.dir}")
    print(f"Schema:  v{version}")
    for table in COUNTED:
        print(f"  {table:<13}{totals[table]}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import logging

    from .recorder import Recorder
    from .server import is_loopback, make_server

    project = find_project(Path(args.project))
    if not is_loopback(args.host):
        print(f"warning: listening on {args.host}, reachable from other machines. "
              "There is no authentication.", file=sys.stderr)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    recorder = Recorder(project, redact_data=not args.no_redact)
    try:
        server = make_server(recorder, args.host, args.port)
    except OSError as exc:
        recorder.close()
        raise Error(f"Could not listen on {args.host}:{args.port}: {exc}") from exc
    print(f"Receiving traces at http://{args.host}:{args.port}/v1/traces "
          f"for project “{project.name}”. Ctrl+C to stop.", flush=True)
    print("OTel exporters: OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/json", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
        recorder.close()
    return 0


def cmd_traces(args: argparse.Namespace) -> int:
    if args.traces_command is None:
        raise Error("Use `agent-eval-loop traces ls` or `agent-eval-loop traces show <id>`")
    project = find_project(Path(args.project))
    conn = project.connect()
    try:
        if args.traces_command == "ls":
            print(views.format_runs(views.list_runs(conn, limit=args.limit, status=args.status)))
        else:
            run = views.find_run(conn, args.run_id)
            print(views.format_run(conn, run, full=args.full))
    finally:
        conn.close()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2
    handler = {"init": cmd_init, "status": cmd_status, "serve": cmd_serve,
               "traces": cmd_traces}[args.command]
    try:
        return handler(args)
    except Error as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
