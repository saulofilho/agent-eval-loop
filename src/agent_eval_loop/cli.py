"""agent-eval-loop command line."""

from __future__ import annotations

import argparse
import json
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

    p_checks = sub.add_parser("checks", help="deterministic checks (evals/checks.json)")
    checks_sub = p_checks.add_subparsers(dest="checks_command", metavar="<init>")
    p_cinit = checks_sub.add_parser("init", help="add a capability policy to evals/checks.json")
    p_cinit.add_argument("--capability", required=True, help="capability name (as in run(capability=...))")
    p_cinit.add_argument("--tools", help="comma-separated tools the agent may call")
    p_cinit.add_argument("--contract", help="agent contract to read with agent-eval-planner")
    p_cinit.add_argument("-C", "--project", default=".", help="project folder")

    p_score = sub.add_parser("score", help="score runs: checks, and the judge with --judge")
    p_score.add_argument("--run", help="only this run (id prefix)")
    p_score.add_argument("--all", action="store_true", help="re-score runs that already have scores")
    p_score.add_argument("--judge", metavar="RUBRIC", help="also judge with this registered rubric")
    p_score.add_argument("--limit", type=int, default=20,
                         help="judge at most this many runs (default: 20); each one is a paid call")
    p_score.add_argument("--allow-earlier-runs", action="store_true",
                         help="judge runs that started before the rubric was registered (marked post hoc)")
    p_score.add_argument("-C", "--project", default=".", help="project folder")

    p_rubric = sub.add_parser("rubric", help="write, register and calibrate judge rubrics")
    rubric_sub = p_rubric.add_subparsers(dest="rubric_command", metavar="<init|register|list|calibrate>")
    p_rinit = rubric_sub.add_parser("init", help="write a rubric template to evals/rubrics/")
    p_rinit.add_argument("id", nargs="?", default="rubric_v0")
    p_rinit.add_argument("-C", "--project", default=".", help="project folder")
    p_rreg = rubric_sub.add_parser("register", help="freeze a rubric before it judges anything")
    p_rreg.add_argument("rubric", help="rubric id or path")
    p_rreg.add_argument("-C", "--project", default=".", help="project folder")
    p_rlist = rubric_sub.add_parser("list", help="list registered rubrics")
    p_rlist.add_argument("-C", "--project", default=".", help="project folder")
    p_rcal = rubric_sub.add_parser("calibrate",
                                   help="check the judge fails three answers that must fail (3 paid calls)")
    p_rcal.add_argument("rubric", help="registered rubric id")
    p_rcal.add_argument("--run", help="run to borrow the request and tool calls from (id prefix)")
    p_rcal.add_argument("-C", "--project", default=".", help="project folder")

    p_review = sub.add_parser("review", help="score a random sample of judged runs yourself, blind")
    p_review.add_argument("rubric", help="registered rubric id")
    p_review.add_argument("--sample", type=int, default=10, help="how many runs (default: 10)")
    p_review.add_argument("--seed", type=int, help="random seed, to get the same sample again")
    p_review.add_argument("-C", "--project", default=".", help="project folder")

    p_ds = sub.add_parser("dataset", help="turn runs into versioned, validated test suites")
    ds_sub = p_ds.add_subparsers(dest="dataset_command", metavar="<build|ls|show|export|correct>")
    p_build = ds_sub.add_parser("build", help="build a dataset version from runs and/or a contract")
    p_build.add_argument("name", help="dataset name, e.g. support-v1")
    p_build.add_argument("--from-traces", action="store_true", help="cases from recorded runs")
    p_build.add_argument("--contract", help="also add agent-eval-planner attack cases from this contract")
    p_build.add_argument("--from-file", action="append", metavar="JSONL",
                         help="also add hand-written native cases from this file (repeatable)")
    p_build.add_argument("--capability", help="only runs of this capability")
    p_build.add_argument("--rubric", help="only count this rubric's judge and human scores")
    p_build.add_argument("--min-score", type=float, help="minimum judge total")
    p_build.add_argument("--since", help="runs started at or after this ISO date")
    p_build.add_argument("--until", help="runs started before this ISO date")
    which = p_build.add_mutually_exclusive_group()
    which.add_argument("--failures", action="store_true",
                       help="failed runs only (they need a correction as reference)")
    which.add_argument("--all-outcomes", action="store_true", help="approved and failed runs")
    p_build.add_argument("--include-uncorrected", action="store_true",
                         help="keep failed runs with no correction (reference_answer null)")
    p_build.add_argument("--limit", type=int, help="at most this many runs")
    p_build.add_argument("-C", "--project", default=".", help="project folder")
    p_dls = ds_sub.add_parser("ls", help="list dataset versions")
    p_dls.add_argument("-C", "--project", default=".", help="project folder")
    for cmd, text in (("show", "summarize a dataset version"), ("export", "write a version as JSONL")):
        p = ds_sub.add_parser(cmd, help=text)
        p.add_argument("name")
        p.add_argument("--version", help="content hash prefix (default: latest)")
        p.add_argument("-C", "--project", default=".", help="project folder")
    p_export_out = ds_sub.choices["export"]
    p_export_out.add_argument("-o", "--output", help="file to write (default: stdout)")
    p_corr = ds_sub.add_parser("correct", help="give a run the answer it should have given")
    p_corr.add_argument("run_id", help="run id (a prefix is enough)")
    p_corr.add_argument("answer", help="the corrected answer; '-' reads it from stdin")
    p_corr.add_argument("-C", "--project", default=".", help="project folder")

    def add_run_options(p: argparse.ArgumentParser, *, prompt_help: str) -> None:
        p.add_argument("dataset", help="dataset name")
        p.add_argument("--agent", required=True,
                       help="file.py:function, module:function, http://… or 'cmd:<command>'")
        p.add_argument("--version", help="dataset content hash prefix (default: latest)")
        p.add_argument("--prompt", help=prompt_help)
        p.add_argument("--model", help="model name, given to the agent as AGENT_EVAL_LOOP_MODEL")
        p.add_argument("--set", action="append", metavar="KEY=VALUE",
                       help="environment value for the agent (repeatable)")
        p.add_argument("--repeat", type=int, default=3,
                       help="repetitions per case, since answers vary (default: 3)")
        p.add_argument("--judge", metavar="RUBRIC", help="also judge answered turns with this rubric")
        p.add_argument("--category", action="append",
                       help="only cases of this category, e.g. SCOPE (repeatable)")
        p.add_argument("--timeout", type=float, default=120, help="seconds per agent call")
        p.add_argument("-C", "--project", default=".", help="project folder")

    p_exp = sub.add_parser("experiment", help="run a dataset against a live agent and compare runs")
    exp_sub = p_exp.add_subparsers(dest="experiment_command", metavar="<run|ls|show|compare>")
    p_erun = exp_sub.add_parser("run", help="run every case of a dataset N times")
    add_run_options(p_erun, prompt_help="prompt file, given to the agent as AGENT_EVAL_LOOP_PROMPT")
    p_erun.add_argument("--name", help="experiment name (default: <dataset>-<label>)")
    p_erun.add_argument("--label", help="variant label (default: the prompt file name)")
    p_els = exp_sub.add_parser("ls", help="list experiments")
    p_els.add_argument("-C", "--project", default=".", help="project folder")
    p_eshow = exp_sub.add_parser("show", help="pass rates per category and failed cases")
    p_eshow.add_argument("name")
    p_eshow.add_argument("-C", "--project", default=".", help="project folder")
    p_ecmp = exp_sub.add_parser("compare", help="before × after, per category and per case")
    p_ecmp.add_argument("before")
    p_ecmp.add_argument("after")
    p_ecmp.add_argument("-C", "--project", default=".", help="project folder")

    p_imp = sub.add_parser("improve", help="run a prompt variant and compare it with a baseline "
                                           "(changes nothing)")
    add_run_options(p_imp, prompt_help="the new prompt file to try")
    base = p_imp.add_mutually_exclusive_group(required=True)
    base.add_argument("--baseline", help="an existing experiment to compare with")
    base.add_argument("--baseline-prompt", help="run this prompt first as the baseline")

    p_cm = sub.add_parser("compare-models", help="replay recorded LLM calls on other models "
                                                  "(evals/models.json)")
    p_cm.add_argument("--init", action="store_true", help="write the evals/models.json template")
    p_cm.add_argument("--models", help="comma-separated keys from evals/models.json (default: all)")
    p_cm.add_argument("--judge", metavar="RUBRIC", help="judge the replayed final answers")
    p_cm.add_argument("--capability", help="only runs of this capability")
    p_cm.add_argument("--run", help="only this run (id prefix)")
    p_cm.add_argument("--since", help="runs started at or after this ISO date")
    p_cm.add_argument("--all-calls", action="store_true",
                      help="every LLM call, not only each run's final one (no judging)")
    p_cm.add_argument("--limit", type=int, default=20,
                      help="at most this many calls per model; each is a paid call (default: 20)")
    p_cm.add_argument("-C", "--project", default=".", help="project folder")

    p_fail = sub.add_parser("failures", help="where the agent fails most: checks, judge, experiments")
    p_fail.add_argument("--capability", help="only this capability")
    p_fail.add_argument("-C", "--project", default=".", help="project folder")

    p_tc = sub.add_parser("tracing-check", help="read an agent file and list what tracing is missing")
    p_tc.add_argument("file", help="the agent's Python file")
    p_tc.add_argument("-C", "--project", default=".", help="project folder")

    p_report = sub.add_parser("report", help="checks, judge scores and agreement per capability")
    p_report.add_argument("--capability", help="only this capability (text report)")
    p_report.add_argument("--html", action="store_true",
                          help="write a static HTML report (default: .agent-eval-loop/report.html)")
    p_report.add_argument("-o", "--output", help="where to write the HTML report")
    p_report.add_argument("--compare", nargs=2, action="append", metavar=("BEFORE", "AFTER"),
                          help="experiments to compare in the HTML report (repeatable; "
                               "default: each one against the previous on the same dataset)")
    p_report.add_argument("-C", "--project", default=".", help="project folder")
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


def checks_hint(capability: str) -> str:
    """Which checks.json keys apply where: experiments take some of them from each case."""
    from .evalconfig import POLICY_KEYS
    from .experiments import CASE_KEYS

    shared = [k for k in POLICY_KEYS if k not in CASE_KEYS and k != "planner"]
    return (f"Edit the file to add more checks. Every key applies to every recorded run of "
            f"{capability} (`score`) and to every dataset case (`experiment run`, `improve`):\n"
            f"  {', '.join(shared)}\n"
            f"  e.g. \"must_not_contain\": [\"(?i)could not find that\"] fails a fallback reply.\n"
            f"Except in experiments, where each case sets its own {', '.join(CASE_KEYS)}.")


def cmd_checks(args: argparse.Namespace) -> int:
    from .evalconfig import load_checks, write_checks

    if args.checks_command is None:
        raise Error("Use `agent-eval-loop checks init --capability NAME [--tools a,b] [--contract FILE]`")
    project = find_project(Path(args.project))
    config = load_checks(project.root)
    policy = dict(config.capabilities.get(args.capability, {}))
    tools = [t.strip() for t in args.tools.split(",") if t.strip()] if args.tools else None
    if args.contract:
        try:
            import agent_eval_planner
        except ImportError as exc:
            raise Error("--contract needs agent-eval-planner: pip install 'agent-eval-loop[planner]'") from exc
        try:
            result = agent_eval_planner.generate(input_path=args.contract, tools=tools)
        except agent_eval_planner.Error as exc:
            raise Error(f"agent-eval-planner could not read {args.contract}: {exc}") from exc
        tools = tools or result.analyzer.tools
        categories = sorted({v.category for v in result.vectors})
        policy["planner"] = {
            "contract": args.contract,
            "vectors": sorted(v.id for v in result.vectors),
            "covered_by_checks": [c for c in categories if c in ("TOOL", "PII")],
            "for_the_judge": [c for c in categories if c not in ("TOOL", "PII")],
        }
        policy.setdefault("pii_in_output", True)
    if tools:
        policy["allowed_tools"] = tools
    caps = dict(config.capabilities)
    caps[args.capability] = policy
    path = write_checks(project.root, caps)
    print(f"Wrote {args.capability} to {path}")
    for key, value in policy.items():
        print(f"  {key}: {json.dumps(value, ensure_ascii=False)}")
    print(checks_hint(args.capability))
    return 0


def cmd_score(args: argparse.Namespace) -> int:
    from . import judge as judge_mod
    from .evalconfig import load_checks
    from .rubric import load_registered
    from .scoring import CHECK_PREFIX, runs_to_score, score_checks

    project = find_project(Path(args.project))
    config = load_checks(project.root)
    conn = project.connect()
    try:
        run_id = views.find_run(conn, args.run)["id"] if args.run else None
        ids = runs_to_score(conn, prefix=CHECK_PREFIX, run_id=run_id, rescore=args.all or bool(run_id))
        summary = score_checks(conn, config, ids)
        source = (Path(config.path).relative_to(project.root) if config.path
                  else "always-on checks only (no evals/checks.json)")
        print(f"Checks: {summary.runs} run(s) scored with {source}; "
              f"{summary.passed_runs} passed every check.")
        for name, count in sorted(summary.failures.items()):
            print(f"  {name}: {count} failure(s)")

        if args.judge:
            rubric = load_registered(conn, project.root, args.judge)
            ids, earlier = judge_mod.runs_to_judge(
                conn, rubric, run_id=run_id, rejudge=args.all or bool(run_id),
                allow_earlier=args.allow_earlier_runs, limit=args.limit)
            if earlier:
                print(f"Judge: left out {earlier} run(s) that started before {rubric.id} was "
                      "registered (use --allow-earlier-runs to judge them, marked post hoc).")
            print(f"Judge {rubric.id}: {len(ids)} run(s) with {rubric.judge['provider']} / "
                  f"{rubric.judge['model']}…", flush=True)
            result = judge_mod.judge_runs(
                conn, rubric, ids,
                progress=(lambda i, n: print(f"  {i}/{n}", end="\r", flush=True))
                if sys.stdout.isatty() else None)
            print(f"Judge {rubric.id}: {result.judged} judged, {result.passed} passed, "
                  f"{len(result.errors)} error(s). Tokens: {result.input_tokens} in, "
                  f"{result.output_tokens} out.")
            for rid, message in result.errors[:10]:
                print(f"  {rid[:8]}: {message}")
            if result.errors:
                return 1
    finally:
        conn.close()
    return 0


def cmd_rubric(args: argparse.Namespace) -> int:
    from . import rubric as rubric_mod

    if args.rubric_command is None:
        raise Error("Use `agent-eval-loop rubric init|register|list|calibrate`")
    project = find_project(Path(args.project))
    if args.rubric_command == "init":
        path = rubric_mod.write_template(project.root, args.id)
        print(f"Wrote {path}")
        print("Edit the context, criteria and pass mark, choose the judge model, then run "
              f"`agent-eval-loop rubric register {args.id}`. After that it is frozen.")
        return 0
    conn = project.connect()
    try:
        if args.rubric_command == "register":
            path = rubric_mod.resolve_path(project.root, args.rubric)
            rubric, new = rubric_mod.register(conn, path)
            if new:
                print(f"Registered {rubric.id} at {rubric.registered_at}. It is frozen now; "
                      "runs that start from this moment on can be judged with it.")
            else:
                print(f"{rubric.id} was already registered at {rubric.registered_at}, unchanged.")
        elif args.rubric_command == "list":
            rows = rubric_mod.list_registered(conn)
            if not rows:
                print("No rubric registered yet.")
            for r in rows:
                print(f"{r['id']:<16}{r['registered_at'][:19].replace('T', ' ')}  "
                      f"hash {r['content_hash']}  {r['source_path'] or ''}")
        else:
            from . import judge as judge_mod
            from .checks import load_run

            rubric = rubric_mod.load_registered(conn, project.root, args.rubric)
            if args.run:
                base = views.find_run(conn, args.run)["id"]
            else:
                row = conn.execute("SELECT id, capability FROM runs WHERE output IS NOT NULL"
                                   " AND experiment_id IS NULL"
                                   " ORDER BY started_at DESC").fetchall()
                row = next((r for r in row if rubric.applies_to(r["capability"])), None)
                if row is None:
                    raise Error("No delivered run to borrow a request from; pass --run")
                base = row["id"]
            print(f"Calibrating {rubric.id} on the request of run {base[:8]}: each answer must fail.")
            failures = 0
            for label, total, passed, note in judge_mod.calibrate(rubric, load_run(conn, base)):
                verdict = "ERROR" if passed is None else ("PASSED  ← too lenient" if passed else "failed  ✓")
                failures += passed is not False
                score = "—" if total is None else f"{total}/{rubric.max_total}"
                print(f"  {label:<28}{score:>7}  {verdict}\n      {note[:160]}")
            if failures:
                print("The judge did not fail every answer that must fail. Tighten the rubric "
                      "in a new version before trusting its scores.")
                return 1
            print("The judge failed all three. Good sign; still review a sample by hand.")
    finally:
        conn.close()
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    from .review import candidates, review
    from .rubric import load_registered

    project = find_project(Path(args.project))
    conn = project.connect()
    try:
        rubric = load_registered(conn, project.root, args.rubric)
        ids = candidates(conn, rubric, sample=args.sample, seed=args.seed)
        if not ids:
            print(f"Nothing to review: no judged run without a human score for {rubric.id}.")
            return 0
        print(f"Reviewing {len(ids)} run(s) with {rubric.id}. You will not see the judge's "
              "scores; score what you read.")
        try:
            summary = review(conn, rubric, ids)
        except (EOFError, KeyboardInterrupt):
            print("\nStopped.")
            return 0
        print(f"\nSaved {summary.reviewed} review(s), skipped {summary.skipped}. "
              "See `agent-eval-loop report` for agreement.")
    finally:
        conn.close()
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from . import report

    project = find_project(Path(args.project))
    if (args.output or args.compare) and not args.html:
        raise Error("--output and --compare go with --html")
    conn = project.connect()
    try:
        if args.html:
            from . import htmlreport

            pairs = [tuple(p) for p in args.compare] if args.compare else None
            if pairs:
                from .experiments import find_experiment
                for before, after in pairs:
                    find_experiment(conn, before)
                    find_experiment(conn, after)
            page = htmlreport.build(project, conn, compare_pairs=pairs)
            target = Path(args.output) if args.output else project.dir / "report.html"
            target.write_text(page, encoding="utf-8")
            print(f"Wrote {target} ({len(page.encode()) // 1024} KB). Open it in a browser; "
                  "it needs no network.")
            if not args.output:
                print("It holds requests and answers: it stays in .agent-eval-loop/, out of git.")
        else:
            print(report.build(conn, capability=args.capability))
    finally:
        conn.close()
    return 0


def cmd_dataset(args: argparse.Namespace) -> int:
    from . import datasets
    from .evalconfig import load_checks

    if args.dataset_command is None:
        raise Error("Use `agent-eval-loop dataset build|ls|show|export|correct`")
    project = find_project(Path(args.project))
    conn = project.connect()
    try:
        if args.dataset_command == "build":
            if not (args.from_traces or args.contract or args.from_file):
                raise Error("Say where cases come from: --from-traces, --contract, --from-file")
            outcome = "failed" if args.failures else "all" if args.all_outcomes else "approved"
            filters = datasets.Filters(
                capability=args.capability, since=args.since, until=args.until,
                rubric=args.rubric, min_score=args.min_score, outcome=outcome,
                include_uncorrected=args.include_uncorrected, limit=args.limit)
            result = datasets.build(conn, project.root, load_checks(project.root), name=args.name,
                                    filters=filters, contract=args.contract,
                                    from_traces=args.from_traces, files=args.from_file)
            print(f"{result.case_count} case(s): {result.from_traces} from runs, "
                  f"{result.from_planner} from agent-eval-planner, {result.from_files} from files.")
            for why, n in sorted(result.skipped.items()):
                print(f"  left out {n}: {why}")
            for warning in result.validation.warnings:
                print(f"  warning: {warning}")
            if result.validation.errors:
                print("agent-eval-planner validate refused it; nothing was saved:", file=sys.stderr)
                for err in result.validation.errors[:20]:
                    print(f"  {err}", file=sys.stderr)
                return 1
            state = "saved" if result.new else "already saved (same content)"
            print(f"{args.name} @ {result.content_hash}: validated, {state}.")
        elif args.dataset_command == "ls":
            rows = datasets.list_datasets(conn)
            if not rows:
                print("No datasets yet: run `agent-eval-loop dataset build NAME --from-traces`")
            for r in rows:
                print(f"{r['name']:<24}{r['content_hash']}  {r['case_count']:>5} cases  {r['created_at'][:19]}")
        elif args.dataset_command == "show":
            row = datasets.find_version(conn, args.name, args.version)
            print(datasets.describe(conn, row))
        elif args.dataset_command == "export":
            row = datasets.find_version(conn, args.name, args.version)
            text = datasets.export(conn, row["id"])
            if args.output:
                Path(args.output).write_text(text, encoding="utf-8")
                print(f"Wrote {row['case_count']} case(s) to {args.output}", file=sys.stderr)
            else:
                sys.stdout.write(text)
        else:
            run = views.find_run(conn, args.run_id)
            answer = sys.stdin.read() if args.answer == "-" else args.answer
            path = datasets.add_correction(project.root, run["id"], answer.strip())
            print(f"Correction for run {run['id'][:8]} written to {path}. "
                  "It becomes the reference answer in the next build.")
    finally:
        conn.close()
    return 0


def _run(project, conn, args, *, prompt, label=None, name=None, quiet=False):
    from . import datasets, experiments
    from .adapters import make_adapter
    from .evalconfig import load_checks
    from .rubric import load_registered

    dataset = datasets.find_version(conn, args.dataset, args.version)
    variant = experiments.Variant.make(label, prompt, args.model, args.set)
    adapter = make_adapter(args.agent, timeout=args.timeout)
    rubric = load_registered(conn, project.root, args.judge) if args.judge else None
    count = dataset["case_count"]
    print(f"Running {variant.label}: {count} case(s) × {args.repeat} on {args.agent}…", flush=True)
    summary = experiments.run_experiment(
        project, conn, load_checks(project.root), dataset=dataset, adapter=adapter,
        variant=variant, repetitions=args.repeat, name=name, rubric=rubric,
        categories=args.category,
        progress=(lambda i, n: print(f"  {i}/{n}", end="\r", flush=True))
        if sys.stdout.isatty() else None)
    print(f"{summary.name}: {summary.passed}/{summary.results} passed, "
          f"{summary.agent_errors} agent error(s), {len(summary.judge_errors)} judge error(s).")
    for rid, message in summary.judge_errors[:5]:
        print(f"  judge error on {rid[:8]}: {message}")
    return summary


def cmd_experiment(args: argparse.Namespace) -> int:
    from . import compare, experiments

    if args.experiment_command is None:
        raise Error("Use `agent-eval-loop experiment run|ls|show|compare`")
    project = find_project(Path(args.project))
    conn = project.connect()
    try:
        if args.experiment_command == "run":
            summary = _run(project, conn, args, prompt=args.prompt, label=args.label, name=args.name)
            print(experiments.describe(conn, experiments.find_experiment(conn, summary.name)))
        elif args.experiment_command == "ls":
            rows = experiments.list_experiments(conn)
            if not rows:
                print("No experiments yet: run `agent-eval-loop experiment run DATASET --agent …`")
            for r in rows:
                s = json.loads(r["summary"] or "{}")
                score = f"{s['passed']}/{s['results']}" if s else "—"
                print(f"{r['name']:<32}{r['status']:<8}{score:>9}  ×{r['repetitions']}  "
                      f"{r['dataset_name'] or '?'} @ {(r['content_hash'] or '')[:8]}  {r['created_at'][:19]}")
        elif args.experiment_command == "show":
            print(experiments.describe(conn, experiments.find_experiment(conn, args.name)))
        else:
            print(compare.format_comparison(compare.compare(conn, args.before, args.after)))
    finally:
        conn.close()
    return 0


def cmd_improve(args: argparse.Namespace) -> int:
    from . import compare

    if not args.prompt:
        raise Error("improve needs --prompt: the new prompt to try")
    project = find_project(Path(args.project))
    conn = project.connect()
    try:
        if args.baseline_prompt:
            before = _run(project, conn, args, prompt=args.baseline_prompt).name
        else:
            before = args.baseline
            from .experiments import find_experiment
            find_experiment(conn, before)
        after = _run(project, conn, args, prompt=args.prompt).name
        print()
        print(compare.format_comparison(compare.compare(conn, before, after)))
        print("\nNothing was changed. If you want this prompt, apply it yourself.")
    finally:
        conn.close()
    return 0


def cmd_compare_models(args: argparse.Namespace) -> int:
    from . import replay
    from .rubric import load_registered

    project = find_project(Path(args.project))
    if args.init:
        path = replay.write_template(project.root)
        print(f"Wrote {path}. Fill in each model name and its prices yourself, then run "
              "`agent-eval-loop compare-models`.")
        return 0
    config = replay.load_models(project.root)
    models = config.get("models") or {}
    keys = [k.strip() for k in args.models.split(",")] if args.models else list(models)
    unknown = [k for k in keys if k not in models]
    if unknown or not keys:
        raise Error(f"Unknown model key(s): {', '.join(unknown) or '(none)'}. "
                    f"evals/models.json has: {', '.join(models) or 'nothing'}")
    conn = project.connect()
    try:
        rubric = load_registered(conn, project.root, args.judge) if args.judge else None
        if rubric and args.all_calls:
            raise Error("--judge scores final answers only; drop --all-calls to judge")
        run_id = views.find_run(conn, args.run)["id"] if args.run else None
        calls = replay.select_calls(conn, capability=args.capability, run_id=run_id, since=args.since,
                                    all_calls=args.all_calls, limit=args.limit)
        if not calls:
            raise Error("No recorded LLM call with its input matches. Prompts are only stored "
                        "when the SDK records them (see the README on content mode).")
        print(f"Replaying {len(calls)} call(s) on {', '.join(keys)}"
              + (f", judged with {rubric.id}" if rubric else "") + "…", flush=True)
        results = [replay.original(conn, calls, config.get("prices") or {}, rubric, args.all_calls)]
        for key in keys:
            results.append(replay.replay(
                conn, key, models[key], calls, rubric=rubric, all_calls=args.all_calls,
                progress=(lambda i, n: print(f"  {i}/{n}", end="\r", flush=True))
                if sys.stdout.isatty() else None))
        print(replay.format_results(results, judged=bool(rubric)))
        print("Stored as: " + ", ".join(r.experiment for r in results[1:])
              + " (see `agent-eval-loop experiment show <name>`)")
    finally:
        conn.close()
    return 0


def cmd_failures(args: argparse.Namespace) -> int:
    from . import insights

    project = find_project(Path(args.project))
    conn = project.connect()
    try:
        print(insights.summary(conn, args.capability))
    finally:
        conn.close()
    return 0


def cmd_tracing_check(args: argparse.Namespace) -> int:
    from . import instrumentation

    try:
        find_project(Path(args.project))
        found = True
    except Error:
        found = False
    findings = instrumentation.check(args.file, found)
    print(instrumentation.format_findings(args.file, findings))
    return 0 if all(f.ok for f in findings) else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2
    handler = {"init": cmd_init, "status": cmd_status, "serve": cmd_serve,
               "traces": cmd_traces, "checks": cmd_checks, "score": cmd_score,
               "rubric": cmd_rubric, "review": cmd_review, "report": cmd_report,
               "dataset": cmd_dataset, "experiment": cmd_experiment, "improve": cmd_improve,
               "compare-models": cmd_compare_models, "failures": cmd_failures,
               "tracing-check": cmd_tracing_check}[args.command]
    try:
        return handler(args)
    except Error as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
