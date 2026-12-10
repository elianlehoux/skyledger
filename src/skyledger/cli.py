"""Command line: ``skyledger update``, ``sources``, ``query``, ``check`` and ``mcp``."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import polars as pl

from skyledger.checks import check_data
from skyledger.config import Settings
from skyledger.http import HttpClient
from skyledger.pipeline import Pipeline, UpdateReport, coverage
from skyledger.query import Database, QueryError
from skyledger.release import (
    SUMS,
    ReleaseError,
    download_prebuilt,
    pack_release,
    previous_sums,
    release_notes,
    same_files,
)
from skyledger.sources import REGISTRY


def _settings(args: argparse.Namespace) -> Settings:
    return Settings.load(
        data_dir=args.data_dir,
        cache_dir=getattr(args, "cache_dir", None),
        min_year=getattr(args, "min_year", None),
    )


def _report_json(report: UpdateReport) -> str:
    return json.dumps(
        {
            "ok": report.ok,
            "changed": report.changed,
            "only_unreachable": report.only_unreachable,
            "sources": [
                {
                    "source": s.source,
                    "country": s.country,
                    "ok": s.ok,
                    "errors": s.errors,
                    "unreachable": s.unreachable,
                    "updated": [o.key for o in s.outcomes if o.status == "updated"],
                    "unchanged": sum(o.status == "unchanged" for o in s.outcomes),
                }
                for s in report.sources
            ],
        },
        indent=2,
        ensure_ascii=False,
    )


def cmd_update(args: argparse.Namespace) -> int:
    settings = _settings(args)
    if args.prebuilt:
        if args.countries:
            print("--countries cannot be used with --prebuilt", file=sys.stderr)
            return 2
        with HttpClient(settings) as http:
            try:
                result = download_prebuilt(settings, http, tag=args.tag, force=args.force)
            except ReleaseError as exc:
                print(f"ERROR {exc}", file=sys.stderr)
                return 1
        print(f"prebuilt {result.tag}: {result.status} ({result.files} files)")
        return 0
    pipeline = Pipeline(settings)
    report = pipeline.update(args.countries, force=args.force)
    if args.report:
        Path(args.report).write_text(_report_json(report) + "\n", encoding="utf-8")
    for s in report.sources:
        updated = sum(o.status == "updated" for o in s.outcomes)
        unchanged = sum(o.status == "unchanged" for o in s.outcomes)
        print(f"{s.source}: {updated} updated, {unchanged} unchanged, {len(s.errors)} failed")
        for err in s.errors:
            print(f"  ERROR {err}", file=sys.stderr)
    return 0 if report.ok else 1


def cmd_sources(args: argparse.Namespace) -> int:
    cov = {row["dataset"]: row for row in coverage(_settings(args)).iter_rows(named=True)}
    for cls in REGISTRY.values():
        print(f"{cls.country}  {cls.id}  ({cls.name})")
        for ds in cls.datasets:
            row = cov.get(ds.id)
            span = f"{row['first_period']} → {row['last_period']}" if row else "not downloaded"
            print(f"    {ds.id:<20} {span:<20} tables: {', '.join(ds.tables)}")
            print(f"    {'':<20} license {ds.license} — {ds.landing_page}")
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    sql = sys.stdin.read() if args.sql == "-" else args.sql
    with Database(_settings(args)) as db:
        try:
            result = db.query_limited(sql, max_rows=args.max_rows)
        except QueryError as exc:
            print(f"ERROR {exc}", file=sys.stderr)
            return 1
    frame = result.frame
    if args.format == "csv":
        sys.stdout.write(frame.write_csv())
    elif args.format == "json":
        sys.stdout.write(frame.write_json() + "\n")
    else:
        with pl.Config(tbl_rows=-1, tbl_cols=-1, fmt_str_lengths=60, tbl_width_chars=200):
            print(frame)
    if result.truncated:
        print(f"(first {args.max_rows} rows; use --max-rows for more)", file=sys.stderr)
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    report = check_data(_settings(args))
    if args.json:
        Path(args.json).write_text(
            json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    rows = ", ".join(f"{n:,} {t}" for t, n in report.rows.items())
    print(f"checked {rows or 'no tables'}")
    for finding in report.findings:
        print(f"  {finding}", file=sys.stderr if finding.level == "error" else sys.stdout)
    failed = report.errors or (args.strict and report.warnings)
    print(
        f"{'FAILED' if failed else 'ok'}: "
        f"{len(report.errors)} error(s), {len(report.warnings)} warning(s)"
    )
    return 1 if failed else 0


def _load_json(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.exists():
        return None
    body: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return body


def cmd_pack(args: argparse.Namespace) -> int:
    settings = _settings(args)
    try:
        assets = pack_release(settings, args.out_dir)
    except ReleaseError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    previous = args.previous or previous_sums(settings)
    changed = previous is None or not same_files(args.out_dir / SUMS, previous)
    notes = release_notes(
        settings, update=_load_json(args.update_report), check=_load_json(args.check_report)
    )
    (args.out_dir / "RELEASE_NOTES.md").write_text(notes, encoding="utf-8")
    result = {
        "changed": changed,
        "previous": str(previous) if previous else None,
        "assets": [p.name for p in assets],
    }
    print(json.dumps(result))
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from skyledger.mcp_server import build_server  # imports the MCP SDK only when needed

    server = build_server(_settings(args), sql_timeout=args.timeout, sql_max_rows=args.max_rows)
    server.run("stdio")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="skyledger", description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="data folder (env SKYLEDGER_DATA_DIR)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    update = sub.add_parser("update", help="download and process new or changed source files")
    update.add_argument(
        "--countries", nargs="+", metavar="CC", help=f"subset of {sorted(REGISTRY)}"
    )
    update.add_argument("--min-year", type=int, help="ignore resources before this year")
    update.add_argument("--cache-dir", type=Path, help="raw file cache (env SKYLEDGER_CACHE_DIR)")
    update.add_argument("--force", action="store_true", help="reprocess everything")
    update.add_argument("--report", type=Path, help="write a JSON report to this file")
    update.add_argument(
        "--prebuilt", action="store_true", help="install the prebuilt dataset from GitHub"
    )
    update.add_argument("--tag", help="prebuilt release tag (default: newest data-* release)")
    update.set_defaults(func=cmd_update)

    sources = sub.add_parser("sources", help="list sources, licenses and local coverage")
    sources.set_defaults(func=cmd_sources)

    query = sub.add_parser("query", help="run SQL over the local tables (DuckDB dialect)")
    query.add_argument("sql", help="SQL text, or - to read it from stdin")
    query.add_argument("--format", choices=["table", "csv", "json"], default="table")
    query.add_argument("--max-rows", type=int, default=1000, help="row cap (default 1000)")
    query.set_defaults(func=cmd_query)

    check = sub.add_parser("check", help="validate the whole data folder before sharing it")
    check.add_argument("--json", type=Path, help="write the findings as JSON to this file")
    check.add_argument("--strict", action="store_true", help="fail on warnings too")
    check.set_defaults(func=cmd_check)

    pack = sub.add_parser("pack", help="write the prebuilt release assets (for maintainers)")
    pack.add_argument("out_dir", type=Path, help="folder for the assets and RELEASE_NOTES.md")
    pack.add_argument("--previous", type=Path, help="SHA256SUMS to compare with")
    pack.add_argument("--update-report", type=Path, help="JSON from update --report")
    pack.add_argument("--check-report", type=Path, help="JSON from check --json")
    pack.set_defaults(func=cmd_pack)

    mcp = sub.add_parser("mcp", help="serve the tables to AI assistants over MCP (stdio)")
    mcp.add_argument("--timeout", type=float, default=10.0, help="run_sql time limit (s)")
    mcp.add_argument("--max-rows", type=int, default=1000, help="run_sql row cap")
    mcp.set_defaults(func=cmd_mcp)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
