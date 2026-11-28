"""Run the evaluation suite against the compose stack and write one JSON report.

    python3 evals/run.py [--report PATH] [--only ID,...]

Exit code: 0 when a report was written (pass/fail policy belongs to the gate), 2 otherwise.
A ``--report`` path inside ``evals/baselines/`` is refused (exit 2): the baseline is never rewritten.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import suite  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vereda RH assistant evaluation suite")
    parser.add_argument("--report", help="report path (default: evals/reports/run-<UTC timestamp>.json)")
    parser.add_argument("--only", help="comma-separated item ids to run (file order is kept)")
    args = parser.parse_args(argv)

    if args.report and suite.is_protected_path(args.report):
        print(f"refusing to write the baseline: {args.report} is inside evals/baselines/ "
              "(the baseline is never regenerated)", file=sys.stderr)
        return 2

    only = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else None
    try:
        items = suite.load_all(only)
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot load items: {exc}", file=sys.stderr)
        return 2
    if only:
        unknown = sorted(only - {i["id"] for i in items})
        if unknown:
            print(f"warning: unknown item ids: {', '.join(unknown)}", file=sys.stderr)

    report = suite.run_all(
        only,
        on_result=lambda r: print(suite.console_line(r), flush=True),
        on_warning=lambda w: print(f"warning: {w}", file=sys.stderr),
    )
    path = Path(args.report) if args.report else suite.default_report_path(report)
    try:
        path = suite.write_report(report, path)
    except OSError as exc:
        print(f"cannot write report {path}: {exc}", file=sys.stderr)
        return 2
    s = report["summary"]
    print(f"report: {path}")
    print(f"summary: pass={s['pass']} fail={s['fail']} error={s['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
