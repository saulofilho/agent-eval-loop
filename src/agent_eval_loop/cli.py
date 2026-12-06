"""Linha de comando do agent-eval-loop."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from . import store
from .errors import Error
from .project import find_project, init_project
from .version import __version__

LABELS = {
    "runs": "execuções",
    "spans": "spans",
    "scores": "notas",
    "datasets": "datasets",
    "experiments": "experimentos",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-eval-loop",
        description="Coleta, dá nota e melhora agentes de LLM, na sua máquina.",
    )
    parser.add_argument("-v", "--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<comando>")

    p_init = sub.add_parser("init", help="cria o projeto local (.agent-eval-loop/)")
    p_init.add_argument("path", nargs="?", default=".", help="pasta do projeto (padrão: atual)")
    p_init.add_argument("-n", "--name", help="nome do projeto (padrão: nome da pasta)")

    p_status = sub.add_parser("status", help="mostra o projeto e o que há no banco")
    p_status.add_argument("path", nargs="?", default=".", help="pasta de onde procurar")
    return parser


def cmd_init(args: argparse.Namespace) -> int:
    project = init_project(Path(args.path), name=args.name)
    print(f"Projeto “{project.name}” criado em {project.dir}")
    print("A pasta fica fora do git: traces podem ter dados pessoais.")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    project = find_project(Path(args.path))
    conn = project.connect()
    try:
        version = store.schema_version(conn)
        totals = store.counts(conn)
    finally:
        conn.close()
    print(f"Projeto: {project.name} ({project.id})")
    print(f"Pasta:   {project.dir}")
    print(f"Esquema: v{version}")
    for table, label in LABELS.items():
        print(f"  {label:<13}{totals[table]}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2
    handler = {"init": cmd_init, "status": cmd_status}[args.command]
    try:
        return handler(args)
    except Error as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1
