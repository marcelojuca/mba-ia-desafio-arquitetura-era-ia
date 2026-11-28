"""Run the evaluation suite against the compose stack and write one JSON report.

    python3 evals/run.py [--report PATH] [--only ID,...]

Exit code: 0 when a report was written (pass/fail policy belongs to the gate), 2 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import suite  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vereda RH assistant evaluation suite")
    parser.add_argument("--report", help="report path (default: evals/reports/run-<UTC timestamp>.json)")
    parser.add_argument("--only", help="comma-separated item ids to run (file order is kept)")
    args = parser.parse_args(argv)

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

    u = suite.urls()
    started = suite.utc_now()
    for warning in suite.reset_services(u):
        print(f"warning: {warning}", file=sys.stderr)

    results = []
    for item in items:
        result = suite.run_item(item, u)
        results.append(result)
        print(suite.console_line(result), flush=True)

    report = suite.build_report(results, started, suite.utc_now())
    path = Path(args.report) if args.report else suite.EVALS_DIR / "reports" / f"run-{report['run_id']}.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"cannot write report {path}: {exc}", file=sys.stderr)
        return 2
    s = report["summary"]
    print(f"report: {path}")
    print(f"summary: pass={s['pass']} fail={s['fail']} error={s['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
