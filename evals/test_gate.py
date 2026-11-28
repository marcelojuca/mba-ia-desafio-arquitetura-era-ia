"""Unit tests for the paired quality gate (stdlib unittest; synthetic reports, no stack needed).

    python3 -m unittest discover -s evals -p 'test_*.py'
"""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gate  # noqa: E402
import suite  # noqa: E402


def item(iid, status, incident=None, reason=None):
    if reason is None:
        reason = "" if status == "pass" else f"{iid} {status} reason"
    return {"id": iid, "suite": "incidents" if incident else "golden", "incident": incident,
            "status": status, "reason": reason, "steps": [], "duration_ms": 1}


def report(*items):
    return {"run_id": "t", "summary": {}, "items": list(items)}


BASELINE = report(
    item("golden-a", "pass"),
    item("golden-b", "pass"),
    item("inc01-x", "fail", "INC-01"),
    item("legacy-known", "fail"),
)


class GateRun:
    """Run gate.main() against temp files; capture stdout and the exit code."""

    def __init__(self, current, baseline=BASELINE, baseline_path=None):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        rp, bp = d / "current.json", d / "baseline.json"
        rp.write_text(json.dumps(current), encoding="utf-8")
        bp.write_text(json.dumps(baseline), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.code = gate.main(["--report", str(rp), "--baseline", str(baseline_path or bp)])
        self.out = out.getvalue()
        self.lines = self.out.splitlines()
        self.tmp.cleanup()

    def line_for(self, iid):
        return next(line for line in self.lines if f" {iid} (" in line)


def all_pass_current(*extra):
    return report(item("golden-a", "pass"), item("golden-b", "pass"), item("inc01-x", "pass", "INC-01"),
                  item("legacy-known", "pass"), *extra)


class GateRules(unittest.TestCase):
    def test_all_pass_approved(self):
        r = GateRun(all_pass_current())
        self.assertEqual(r.code, 0)
        self.assertEqual(r.lines[-1], "gate: APPROVED")
        self.assertIn("baseline: FAIL  now: PASS", r.line_for("inc01-x"))

    def test_regression_rejected(self):
        cur = all_pass_current()
        cur["items"][1] = item("golden-b", "fail")
        r = GateRun(cur)
        self.assertEqual(r.code, 1)
        line = r.line_for("golden-b")
        self.assertTrue(line.startswith("FAIL"))
        self.assertIn("baseline: PASS  now: FAIL", line)
        self.assertEqual(r.lines[-1], "gate: REJECTED (0 incident items failing, 1 regressions, "
                                      "0 new failing, 0 evaluator errors)")

    def test_incident_fail_rejected(self):
        cur = all_pass_current()
        cur["items"][2] = item("inc01-x", "fail", "INC-01", reason='answer contains "R$ 35,00"')
        r = GateRun(cur)
        self.assertEqual(r.code, 1)
        idx = r.lines.index(r.line_for("inc01-x"))
        self.assertIn("(INC-01)", r.lines[idx])
        self.assertIn("baseline: FAIL  now: FAIL", r.lines[idx])
        self.assertIn('reason: answer contains "R$ 35,00"', r.lines[idx + 1])
        self.assertIn("1 incident items failing", r.lines[-1])

    def test_new_item_must_pass(self):
        r = GateRun(all_pass_current(item("brand-new", "fail")))
        self.assertEqual(r.code, 1)
        self.assertIn("baseline: NEW  now: FAIL", r.line_for("brand-new"))
        self.assertIn("1 new failing", r.lines[-1])

    def test_new_item_passing_shown_new(self):
        r = GateRun(all_pass_current(item("inc05-new", "pass", "INC-05")))
        self.assertEqual(r.code, 0)
        self.assertIn("baseline: NEW  now: PASS", r.line_for("inc05-new"))

    def test_error_exit_2(self):
        cur = all_pass_current()
        cur["items"][0] = item("golden-a", "error", reason="edge unreachable: http://localhost:8000")
        r = GateRun(cur)
        self.assertEqual(r.code, 2)
        self.assertTrue(r.line_for("golden-a").startswith("ERROR"))
        self.assertIn("now: ERROR", r.line_for("golden-a"))
        self.assertTrue(r.lines[-1].startswith("gate: REJECTED"))
        self.assertIn("1 evaluator errors", r.lines[-1])

    def test_error_beats_reject(self):
        cur = all_pass_current(item("brand-new", "fail"))
        cur["items"][0] = item("golden-a", "error")
        self.assertEqual(GateRun(cur).code, 2)

    def test_missing_item_is_error(self):
        cur = all_pass_current()
        del cur["items"][1]
        r = GateRun(cur)
        self.assertEqual(r.code, 2)
        self.assertTrue(r.line_for("golden-b").startswith("ERROR"))
        self.assertIn("missing from the current report", r.out)

    def test_known_fail_allowed(self):
        cur = all_pass_current()
        cur["items"][3] = item("legacy-known", "fail")
        r = GateRun(cur)
        self.assertEqual(r.code, 0)
        self.assertTrue(r.line_for("legacy-known").startswith("KNOWN-FAIL"))
        self.assertEqual(r.lines[-1], "gate: APPROVED")

    def test_baseline_unreadable(self):
        r = GateRun(all_pass_current(), baseline_path="/nonexistent/baseline.json")
        self.assertEqual(r.code, 2)
        self.assertTrue(r.lines[-1].startswith("gate: ERROR baseline not readable: /nonexistent/baseline.json"))

    def test_report_unreadable(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gate.main(["--report", "/nonexistent/r.json"])
        self.assertEqual(code, 2)
        self.assertIn("gate: ERROR report not readable", out.getvalue())

    def test_failures_listed_first(self):
        cur = all_pass_current()
        cur["items"][3] = item("legacy-known", "fail")
        r = GateRun(cur)
        self.assertTrue(r.lines[0].startswith("KNOWN-FAIL"))
        self.assertTrue(r.lines[-2].startswith("report: "))

    def test_real_baseline_against_itself_rejects_incidents(self):
        baseline = gate.load_report(gate.DEFAULT_BASELINE)
        result = gate.compare(baseline, baseline)
        self.assertEqual(result["exit"], 1)
        self.assertEqual(result["counts"]["regression"], 0)
        self.assertGreater(result["counts"]["incident"], 0)


class BaselineProtection(unittest.TestCase):
    def test_protected_path(self):
        self.assertTrue(suite.is_protected_path(suite.BASELINES_DIR / "v1-baseline.json"))
        self.assertTrue(suite.is_protected_path(suite.BASELINES_DIR / "x" / "y.json"))
        self.assertFalse(suite.is_protected_path(suite.REPORTS_DIR / "run.json"))

    def test_write_report_refuses_baselines(self):
        with self.assertRaises(PermissionError):
            suite.write_report({"items": []}, suite.BASELINES_DIR / "v1-baseline.json")

    def test_run_py_refuses_baseline(self):
        before = gate.DEFAULT_BASELINE.read_bytes()
        out = subprocess.run([sys.executable, str(suite.EVALS_DIR / "run.py"), "--report",
                              str(gate.DEFAULT_BASELINE)], capture_output=True, text=True, timeout=30)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("refusing to write the baseline", out.stderr)
        self.assertEqual(gate.DEFAULT_BASELINE.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
