"""Paired quality gate: compare each item of a suite run with the same item in the baseline.

    python3 evals/gate.py [--report PATH] [--baseline PATH]

Without ``--report`` the gate runs the whole suite (``suite.run_all()``) against the compose stack
and writes the report under ``evals/reports/``; with ``--report`` it only reads that report.
The baseline (default ``evals/baselines/v1-baseline.json``) is read-only: the gate never writes it.

Rules, per item id:
- any item ``error``, or a baseline item missing from the current report      -> exit 2
- baseline ``pass`` and now not ``pass``                       (regression)   -> exit 1
- item has an ``incident`` and now not ``pass``                (incident)     -> exit 1
- item absent from the baseline and now not ``pass``           (new failing)  -> exit 1
- otherwise exit 0. A non-incident item failing in both runs is ``KNOWN-FAIL`` and does not reject.
An unreadable baseline (or ``--report``) also exits 2.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import suite  # noqa: E402

DEFAULT_BASELINE = suite.BASELINES_DIR / "v1-baseline.json"
STATUS_WIDTH = len("KNOWN-FAIL")


def load_report(path: Path | str) -> dict:
    """Read a report JSON; raise ``ValueError`` when it is not a report with an ``items`` list."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("no items list")
    for item in data["items"]:
        if not isinstance(item, dict) or "id" not in item or "status" not in item:
            raise ValueError("item without id/status")
    return data


def compare(current: dict, baseline: dict) -> dict:
    """Return ``{"rows": [...], "counts": {...}, "exit": 0|1|2}`` for a current report vs a baseline.

    Each row: ``label`` (PASS, FAIL, KNOWN-FAIL, ERROR), ``id``, ``incident``, ``baseline``
    (PASS/FAIL/ERROR/NEW), ``now`` (PASS/FAIL/ERROR), ``reason``, ``kind`` (why it rejects or None).
    """
    base = {i["id"]: i for i in baseline["items"]}
    seen = set()
    rows = []
    counts = {"incident": 0, "regression": 0, "new": 0, "error": 0}

    for item in current["items"]:
        iid = item["id"]
        seen.add(iid)
        b = base.get(iid)
        b_label = b["status"].upper() if b else "NEW"
        now = item["status"]
        incident = item.get("incident") or (b.get("incident") if b else None)
        kind = None
        if now == "pass":
            label = "PASS"
        elif now == "error" or now not in ("pass", "fail"):
            label, kind = "ERROR", "error"
        elif incident:
            label, kind = "FAIL", "incident"
        elif b is None:
            label, kind = "FAIL", "new"
        elif b["status"] == "pass":
            label, kind = "FAIL", "regression"
        else:
            label = "KNOWN-FAIL"
        if kind:
            counts[kind] += 1
        rows.append({"label": label, "id": iid, "incident": incident, "baseline": b_label,
                     "now": "ERROR" if label == "ERROR" else now.upper(),
                     "reason": item.get("reason") or "", "kind": kind})

    for iid, b in base.items():
        if iid in seen:
            continue
        counts["error"] += 1
        rows.append({"label": "ERROR", "id": iid, "incident": b.get("incident"),
                     "baseline": b["status"].upper(), "now": "ERROR",
                     "reason": "item missing from the current report (evaluator did not run it)",
                     "kind": "error"})

    if counts["error"]:
        code = 2
    elif counts["incident"] or counts["regression"] or counts["new"]:
        code = 1
    else:
        code = 0
    return {"rows": rows, "counts": counts, "exit": code}


def verdict_line(result: dict) -> str:
    if result["exit"] == 0:
        return "gate: APPROVED"
    c = result["counts"]
    return (f"gate: REJECTED ({c['incident']} incident items failing, {c['regression']} regressions, "
            f"{c['new']} new failing, {c['error']} evaluator errors)")


def render(result: dict, report_path: str) -> list[str]:
    """Per-item lines (non-pass first, then pass, each in report order), report path, verdict."""
    rows = result["rows"]
    ordered = [r for r in rows if r["label"] != "PASS"] + [r for r in rows if r["label"] == "PASS"]
    heads = [f"{r['id']} ({r['incident'] or '-'})" for r in ordered]
    width = max((len(h) for h in heads), default=0)
    lines = []
    for r, head in zip(ordered, heads):
        lines.append(f"{r['label']:<{STATUS_WIDTH}} {head:<{width}}  baseline: {r['baseline']}  now: {r['now']}"
                     .rstrip())
        if r["label"] != "PASS":
            lines.append(f"{'':<{STATUS_WIDTH}}   reason: {r['reason'] or '(none)'}")
    lines.append(f"report: {report_path}")
    lines.append(verdict_line(result))
    return lines


def display_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(suite.REPO_ROOT))
    except ValueError:
        return str(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Paired quality gate against the v1 baseline")
    parser.add_argument("--report", help="compare this existing report instead of running the suite")
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE),
                        help="baseline report (default: evals/baselines/v1-baseline.json)")
    args = parser.parse_args(argv)

    try:
        baseline = load_report(args.baseline)
    except (OSError, ValueError) as exc:
        print(f"gate: ERROR baseline not readable: {args.baseline} ({exc})")
        return 2

    if args.report:
        report_path = Path(args.report)
        try:
            current = load_report(report_path)
        except (OSError, ValueError) as exc:
            print(f"gate: ERROR report not readable: {args.report} ({exc})")
            return 2
    else:
        try:
            current = suite.run_all(
                on_result=lambda r: print(f"  ran {r['status'].upper():<5} {r['id']}", file=sys.stderr, flush=True),
                on_warning=lambda w: print(f"warning: {w}", file=sys.stderr),
            )
        except (OSError, ValueError, KeyError) as exc:
            print(f"gate: ERROR cannot load items: {exc}")
            return 2
        try:
            report_path = suite.write_report(current, suite.default_report_path(current))
        except OSError as exc:
            print(f"gate: ERROR cannot write report: {exc}")
            return 2

    result = compare(current, baseline)
    for line in render(result, display_path(report_path)):
        print(line)
    return result["exit"]


if __name__ == "__main__":
    sys.exit(main())
