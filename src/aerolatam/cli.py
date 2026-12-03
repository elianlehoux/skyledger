"""Command line: ``aerolatam update``, ``aerolatam sources``."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from aerolatam.config import Settings
from aerolatam.pipeline import Pipeline, UpdateReport, coverage
from aerolatam.sources import REGISTRY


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
            "sources": [
                {
                    "source": s.source,
                    "country": s.country,
                    "ok": s.ok,
                    "errors": s.errors,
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
    pipeline = Pipeline(_settings(args))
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aerolatam", description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="data folder (env AEROLATAM_DATA_DIR)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    update = sub.add_parser("update", help="download and process new or changed source files")
    update.add_argument(
        "--countries", nargs="+", metavar="CC", help=f"subset of {sorted(REGISTRY)}"
    )
    update.add_argument("--min-year", type=int, help="ignore resources before this year")
    update.add_argument("--cache-dir", type=Path, help="raw file cache (env AEROLATAM_CACHE_DIR)")
    update.add_argument("--force", action="store_true", help="reprocess everything")
    update.add_argument("--report", type=Path, help="write a JSON report to this file")
    update.set_defaults(func=cmd_update)

    sources = sub.add_parser("sources", help="list sources, licenses and local coverage")
    sources.set_defaults(func=cmd_sources)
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
