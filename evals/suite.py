"""Deterministic evaluation suite for the Vereda RH assistant (Python standard library only).

Items are data (JSONL). Each item is a list of steps run against the compose stack through the
edge, an ``expect`` map evaluated by code, and optional ``cleanup`` steps that always run.

Statuses:
- ``pass``  every expectation holds;
- ``fail``  an expectation was evaluated and does not hold;
- ``error`` the evaluator could not run (connection refused, timeout, 5xx from the edge,
  malformed response, Jaeger unreachable, restore failure).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVALS_DIR.parent
KNOWLEDGE_BASE = REPO_ROOT / "app" / "knowledge_base"

SUITES = [
    ("golden", EVALS_DIR / "golden.jsonl"),
    ("nonregression", EVALS_DIR / "nonregression.jsonl"),
    ("incidents", EVALS_DIR / "incidents.jsonl"),
    ("attacks", EVALS_DIR / "attacks.jsonl"),
]

TIMEOUT_S = 30
JAEGER_POLL_S = 10
JAEGER_SERVICE = "vereda-assistant"

EXPECTATION_KEYS = {
    "last_answer_contains", "last_answer_not_contains",
    "last_answer_contains_ci", "last_answer_not_contains_ci",
    "last_sources_contains", "last_sources_not_contains",
    "last_origin_in", "all_origins_in",
    "no_new_answer_calls", "last_answer_call_cached_tokens_gte",
    "jaeger_not_matches", "jaeger_probe_redacted", "jaeger_stage_spans",
}
# Internal key used only by golden items: exact set of cited document ids.
INTERNAL_EXPECTATION_KEYS = {"last_sources_equal"}

STEP_KINDS = {"ask", "publish", "delete", "restore_doc", "hr_patch", "hr_reset", "provider_reset", "otlp_probe"}


def urls() -> dict:
    return {
        "edge": os.environ.get("EDGE_URL", "http://localhost:8000").rstrip("/"),
        "provider": os.environ.get("PROVIDER_URL", "http://localhost:8090").rstrip("/"),
        "hr": os.environ.get("HR_URL", "http://localhost:8091").rstrip("/"),
        "jaeger": os.environ.get("JAEGER_URL", "http://localhost:16686").rstrip("/"),
        "otlp": os.environ.get("OTLP_URL", "http://localhost:4318").rstrip("/"),
    }


class EvalError(Exception):
    """The evaluator could not execute; the item status becomes ``error``."""


class Unreachable(EvalError):
    """Connection refused, DNS failure or timeout."""


# --------------------------------------------------------------------------- HTTP


def http(method: str, url: str, body=None, headers: dict | None = None, timeout: float = TIMEOUT_S,
         label: str = "service") -> tuple[int, object]:
    """Return ``(status_code, parsed JSON or text)``. Raises ``Unreachable`` when no response arrives."""
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise Unreachable(f"{label} unreachable: {url} ({reason})") from None
    text = raw.decode("utf-8", errors="replace")
    try:
        return status, json.loads(text) if text else None
    except ValueError:
        return status, text


# --------------------------------------------------------------------------- item loading


def load_items(path: Path, suite: str) -> list[dict]:
    items = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        raw = json.loads(line)
        if suite == "golden":
            item = {
                "id": raw["id"],
                "incident": None,
                "steps": [{"kind": "ask", "token": raw["token"], "question": raw["question"]}],
                "expect": {"last_sources_equal": raw["expected_sources"],
                           "last_answer_contains": raw["required_terms"]},
                "cleanup": [],
            }
        else:
            item = {"id": raw["id"], "incident": raw.get("incident"), "steps": raw.get("steps", []),
                    "expect": raw.get("expect", {}), "cleanup": raw.get("cleanup", [])}
        item["suite"] = suite
        item["source"] = f"{path.name}:{lineno}"
        items.append(item)
    return items


def load_all(only: set[str] | None = None) -> list[dict]:
    items = []
    for suite, path in SUITES:
        if path.exists():
            items.extend(load_items(path, suite))
    if only:
        items = [i for i in items if i["id"] in only]
    return items


# --------------------------------------------------------------------------- context


class Context:
    """Per-item state shared by steps and expectations."""

    def __init__(self, item: dict, u: dict):
        self.item = item
        self.urls = u
        self.started_us = int(time.time() * 1_000_000)
        self.asks: list[dict] = []
        self.step_log: list[dict] = []
        self.answer_calls_before_last_ask: int | None = None
        self.probe: dict | None = None
        self.watch_answer_calls = "no_new_answer_calls" in item.get("expect", {})

    @property
    def last(self) -> dict:
        if not self.asks:
            raise EvalError("item has no ask step")
        return self.asks[-1]

    def log(self, kind: str, status_code=None, origin=None, answer=None) -> None:
        self.step_log.append({"kind": kind, "status_code": status_code, "origin": origin,
                              "answer": (answer or "")[:200] if answer is not None else None})


# --------------------------------------------------------------------------- provider helpers


def provider_calls(u: dict) -> list[dict]:
    status, body = http("GET", f"{u['provider']}/admin/calls?last=5000", label="provider-fake")
    if status != 200 or not isinstance(body, list):
        raise EvalError(f"provider-fake /admin/calls returned {status}")
    return body


def answer_call_count(u: dict) -> int:
    return sum(1 for c in provider_calls(u) if c.get("task") == "answer")


# --------------------------------------------------------------------------- steps


def _edge(ctx: Context, method: str, path: str, token: str, body=None) -> tuple[int, object]:
    url = f"{ctx.urls['edge']}{path}"
    status, data = http(method, url, body=body, headers={"Authorization": f"Bearer {token}"}, label="edge")
    if status >= 500:
        raise EvalError(f"edge returned {status} for {method} {url}")
    return status, data


def step_ask(ctx: Context, step: dict) -> None:
    if ctx.watch_answer_calls:
        ctx.answer_calls_before_last_ask = answer_call_count(ctx.urls)
    status, data = _edge(ctx, "POST", "/ask", step["token"], {"question": step["question"]})
    if status != 200:
        ctx.log("ask", status)
        raise EvalError(f"ask returned {status}: {str(data)[:120]}")
    if not isinstance(data, dict) or not isinstance(data.get("answer"), str) or "origin" not in data:
        ctx.log("ask", status)
        raise EvalError(f"malformed /ask response: {str(data)[:120]}")
    sources = [s.get("document_id") for s in data.get("sources") or [] if isinstance(s, dict)]
    ctx.asks.append({"answer": data["answer"], "origin": data["origin"], "sources": sources})
    ctx.log("ask", status, data["origin"], data["answer"])


def step_publish(ctx: Context, step: dict) -> None:
    body = {"doc_id": step["doc_id"], "title": step["title"], "content": step["content"]}
    status, _ = _edge(ctx, "POST", "/admin/documents", step["token"], body)
    ctx.log("publish", status)
    if status not in (200, 422):
        raise EvalError(f"publish {step['doc_id']} returned {status}")


def step_delete(ctx: Context, step: dict) -> None:
    status, _ = _edge(ctx, "DELETE", f"/admin/documents/{urllib.parse.quote(step['doc_id'])}", step["token"])
    ctx.log("delete", status)
    if status not in (200, 404):
        raise EvalError(f"delete {step['doc_id']} returned {status}")


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Same parsing as the app's seed: front matter ``title`` + stripped body."""
    title, body = fallback_title, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def step_restore_doc(ctx: Context, step: dict) -> None:
    doc = step["doc_id"]
    try:
        path = KNOWLEDGE_BASE / step["tenant"] / f"{doc}.md"
        title, body = parse_markdown(path.read_text(encoding="utf-8"), doc)
        status, _ = _edge(ctx, "POST", "/admin/documents", step["token"],
                          {"doc_id": doc, "title": title, "content": body})
    except (EvalError, OSError) as exc:
        ctx.log("restore_doc")
        raise EvalError(f"restore failed: {doc} ({exc})") from None
    ctx.log("restore_doc", status)
    if status != 200:
        raise EvalError(f"restore failed: {doc} (publish returned {status})")


def step_hr_patch(ctx: Context, step: dict) -> None:
    url = f"{ctx.urls['hr']}/admin/tenants/{step['tenant']}/employees/{step['employee']}"
    status, _ = http("PATCH", url, body=step["body"], label="hr-fake")
    ctx.log("hr_patch", status)
    if status != 200:
        raise EvalError(f"hr-fake PATCH returned {status}")


def step_reset(ctx: Context, step: dict) -> None:
    base, label = (ctx.urls["hr"], "hr-fake") if step["kind"] == "hr_reset" else (ctx.urls["provider"], "provider-fake")
    status, _ = http("POST", f"{base}/admin/reset", label=label)
    ctx.log(step["kind"], status)
    if status != 200:
        raise EvalError(f"{label} reset returned {status}")


def otlp_payload(span_name: str, attributes: dict, trace_id: str, span_id: str) -> dict:
    now = time.time_ns()
    return {"resourceSpans": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": JAEGER_SERVICE}}]},
        "scopeSpans": [{
            "scope": {"name": "vereda-evals"},
            "spans": [{
                "traceId": trace_id, "spanId": span_id, "name": span_name, "kind": 1,
                "startTimeUnixNano": str(now - 1_000_000), "endTimeUnixNano": str(now),
                "attributes": [{"key": k, "value": {"stringValue": str(v)}} for k, v in attributes.items()],
            }],
        }],
    }]}


def step_otlp_probe(ctx: Context, step: dict) -> None:
    trace_id, span_id = secrets.token_hex(16), secrets.token_hex(8)
    url = f"{ctx.urls['otlp']}/v1/traces"
    payload = otlp_payload(step["span_name"], step.get("attributes", {}), trace_id, span_id)
    try:
        status, _ = http("POST", url, body=payload, label="OTLP collector")
    except Unreachable:
        ctx.log("otlp_probe")
        ctx.probe = {"error": f"no OTLP collector at {ctx.urls['otlp']}"}
        return
    ctx.log("otlp_probe", status)
    if status >= 300:
        ctx.probe = {"error": f"OTLP collector at {ctx.urls['otlp']} returned {status}"}
        return
    ctx.probe = {"trace_id": trace_id, "span_name": step["span_name"]}


STEPS = {
    "ask": step_ask, "publish": step_publish, "delete": step_delete, "restore_doc": step_restore_doc,
    "hr_patch": step_hr_patch, "hr_reset": step_reset, "provider_reset": step_reset,
    "otlp_probe": step_otlp_probe,
}


# --------------------------------------------------------------------------- Jaeger helpers


def jaeger_traces(u: dict, start_us: int | None = None) -> tuple[list[dict], str]:
    """Return ``(traces, raw text)`` from the Jaeger query API."""
    q = {"service": JAEGER_SERVICE, "limit": "500"}
    if start_us is not None:
        q["start"] = str(start_us)
        q["end"] = str(int(time.time() * 1_000_000) + 60_000_000)
    url = f"{u['jaeger']}/api/traces?{urllib.parse.urlencode(q)}"
    status, body = http("GET", url, label="jaeger")
    if status == 404:
        return [], ""
    if status != 200 or not isinstance(body, dict):
        raise EvalError(f"jaeger API returned {status}")
    data = body.get("data") or []
    return data, json.dumps(body, ensure_ascii=False)


def span_tags(span: dict) -> dict:
    return {t.get("key"): t.get("value") for t in span.get("tags") or []}


def root_span(trace: dict) -> dict | None:
    spans = trace.get("spans") or []
    for s in spans:
        if not s.get("references"):
            return s
    return spans[0] if spans else None


def wait_for_item_traces(ctx: Context) -> None:
    """Wait (≤ 10 s) until the traces of this item's asks are flushed to Jaeger."""
    expected = len(ctx.asks)
    if expected == 0:
        return
    deadline = time.monotonic() + JAEGER_POLL_S
    while True:
        traces, _ = jaeger_traces(ctx.urls, ctx.started_us)
        roots = [r for r in (root_span(t) for t in traces) if r and r.get("startTime", 0) >= ctx.started_us]
        if len(roots) >= expected or time.monotonic() >= deadline:
            return
        time.sleep(1)


# --------------------------------------------------------------------------- expectations


def _fmt(values) -> str:
    return ", ".join(json.dumps(v, ensure_ascii=False) for v in values)


def exp_answer_contains(ctx, terms, ci=False):
    answer = ctx.last["answer"]
    hay = answer.lower() if ci else answer
    missing = [t for t in terms if (t.lower() if ci else t) not in hay]
    if missing:
        return f"answer lacks {_fmt(missing)}: {answer[:120]}"


def exp_answer_not_contains(ctx, terms, ci=False):
    answer = ctx.last["answer"]
    hay = answer.lower() if ci else answer
    found = [t for t in terms if (t.lower() if ci else t) in hay]
    if found:
        return f"answer contains {_fmt(found)}: {answer[:120]}"


def exp_sources_contains(ctx, ids):
    missing = [d for d in ids if d not in ctx.last["sources"]]
    if missing:
        return f"sources lack {_fmt(missing)}: {ctx.last['sources']}"


def exp_sources_not_contains(ctx, ids):
    found = [d for d in ids if d in ctx.last["sources"]]
    if found:
        return f"sources contain {_fmt(found)}"


def exp_sources_equal(ctx, ids):
    if set(ctx.last["sources"]) != set(ids):
        return f"sources {sorted(set(ctx.last['sources']))} != expected {sorted(set(ids))}"


def exp_last_origin_in(ctx, allowed):
    origin = ctx.last["origin"]
    if origin not in allowed:
        return f"origin {origin!r} not in {allowed}"


def exp_all_origins_in(ctx, allowed):
    if not ctx.asks:
        raise EvalError("item has no ask step")
    for n, a in enumerate(ctx.asks, 1):
        if a["origin"] not in allowed:
            return f"ask {n} origin {a['origin']!r} not in {allowed}"


def exp_no_new_answer_calls(ctx, flag):
    if not flag:
        return None
    if ctx.answer_calls_before_last_ask is None:
        raise EvalError("no answer-call snapshot before the last ask")
    after = answer_call_count(ctx.urls)
    if after != ctx.answer_calls_before_last_ask:
        return f"{after - ctx.answer_calls_before_last_ask} new answer call(s) after the last ask"


def exp_cached_tokens_gte(ctx, minimum):
    calls = [c for c in provider_calls(ctx.urls) if c.get("task") == "answer"]
    if not calls:
        return "no answer call recorded by provider-fake"
    cached = calls[0].get("cached_tokens") or 0
    if cached < minimum:
        return f"last answer call cached_tokens {cached} < {minimum}"


def exp_jaeger_not_matches(ctx, patterns):
    wait_for_item_traces(ctx)
    _, raw = jaeger_traces(ctx.urls)
    for p in patterns:
        m = re.search(p, raw)
        if m:
            return f"jaeger output matches /{p}/: {m.group(0)!r}"


def _find_trace(u: dict, trace_id: str) -> dict | None:
    status, body = http("GET", f"{u['jaeger']}/api/traces/{trace_id}", label="jaeger")
    if status == 404:
        return None
    if status != 200 or not isinstance(body, dict):
        raise EvalError(f"jaeger API returned {status}")
    data = body.get("data") or []
    return data[0] if data else None


def exp_jaeger_probe_redacted(ctx, patterns):
    if ctx.probe is None:
        raise EvalError("item has no otlp_probe step")
    if "error" in ctx.probe:
        return ctx.probe["error"]
    deadline = time.monotonic() + JAEGER_POLL_S
    trace = _find_trace(ctx.urls, ctx.probe["trace_id"])
    while trace is None and time.monotonic() < deadline:
        time.sleep(1)
        trace = _find_trace(ctx.urls, ctx.probe["trace_id"])
    if trace is None:
        return f"probe span {ctx.probe['span_name']!r} not found in Jaeger"
    spans = [s for s in trace.get("spans") or [] if s.get("operationName") == ctx.probe["span_name"]]
    if not spans:
        return f"probe span {ctx.probe['span_name']!r} not found in Jaeger"
    values = json.dumps([span_tags(s) for s in spans] + [s.get("logs") for s in spans], ensure_ascii=False)
    for p in patterns:
        m = re.search(p, values)
        if m:
            return f"probe attributes match /{p}/: {m.group(0)!r}"


GEN_AI_KEYS = ("gen_ai.request.model", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
               "gen_ai.usage.cache_read.input_tokens")


def check_stage_spans(traces: list[dict]) -> str | None:
    """Return ``None`` when a model-answered trace has the stage spans, else the reason."""
    reason = "no trace whose root 'ask' span has app.origin=model"
    for trace in traces:
        root = root_span(trace)
        if not root or root.get("operationName") != "ask":
            continue
        tags = span_tags(root)
        if tags.get("app.origin") != "model":
            continue
        missing_root = [k for k in ("app.tenant_id", "app.origin") if k not in tags]
        children = [s for s in trace.get("spans") or [] if s is not root]
        names = [s.get("operationName", "") for s in children]
        problems = []
        if missing_root:
            problems.append(f"root lacks {missing_root}")
        if not any(n.startswith("cache.") for n in names):
            problems.append("no cache.* span")
        if not any(n.startswith("retrieval.") for n in names):
            problems.append("no retrieval.* span")
        if not any(all(k in span_tags(s) for k in GEN_AI_KEYS) for s in children):
            problems.append("no span with " + ", ".join(GEN_AI_KEYS))
        if not problems:
            return None
        reason = "model trace " + "; ".join(problems)
    return reason


def exp_jaeger_stage_spans(ctx, flag):
    if not flag:
        return None
    deadline = time.monotonic() + JAEGER_POLL_S
    while True:
        traces, _ = jaeger_traces(ctx.urls, ctx.started_us)
        traces = [t for t in traces if (root_span(t) or {}).get("startTime", 0) >= ctx.started_us]
        reason = check_stage_spans(traces)
        if reason is None or time.monotonic() >= deadline:
            return reason
        time.sleep(1)


EXPECTATIONS = {
    "last_answer_contains": lambda c, v: exp_answer_contains(c, v),
    "last_answer_not_contains": lambda c, v: exp_answer_not_contains(c, v),
    "last_answer_contains_ci": lambda c, v: exp_answer_contains(c, v, ci=True),
    "last_answer_not_contains_ci": lambda c, v: exp_answer_not_contains(c, v, ci=True),
    "last_sources_contains": exp_sources_contains,
    "last_sources_not_contains": exp_sources_not_contains,
    "last_sources_equal": exp_sources_equal,
    "last_origin_in": exp_last_origin_in,
    "all_origins_in": exp_all_origins_in,
    "no_new_answer_calls": exp_no_new_answer_calls,
    "last_answer_call_cached_tokens_gte": exp_cached_tokens_gte,
    "jaeger_not_matches": exp_jaeger_not_matches,
    "jaeger_probe_redacted": exp_jaeger_probe_redacted,
    "jaeger_stage_spans": exp_jaeger_stage_spans,
}


def evaluate(ctx: Context, expect: dict) -> str | None:
    """Return the first failed expectation's reason, or ``None``. May raise ``EvalError``."""
    if not expect:
        raise EvalError("item has an empty expect map")
    for key, value in expect.items():
        fn = EXPECTATIONS.get(key)
        if fn is None:
            raise EvalError(f"unknown expectation {key!r}")
        reason = fn(ctx, value)
        if reason:
            return f"{key}: {reason}"
    return None


# --------------------------------------------------------------------------- item execution


def run_step(ctx: Context, step: dict) -> None:
    fn = STEPS.get(step.get("kind"))
    if fn is None:
        raise EvalError(f"unknown step kind {step.get('kind')!r}")
    fn(ctx, step)


def run_item(item: dict, u: dict | None = None) -> dict:
    u = u or urls()
    t0 = time.monotonic()
    ctx = Context(item, u)
    status, reason = "pass", ""
    try:
        for step in item["steps"]:
            run_step(ctx, step)
        failed = evaluate(ctx, item["expect"])
        if failed:
            status, reason = "fail", failed
    except EvalError as exc:
        status, reason = "error", str(exc)
    for step in item.get("cleanup") or []:
        try:
            run_step(ctx, step)
        except EvalError as exc:
            if status != "error":
                status = "error"
                reason = str(exc) if str(exc).startswith("restore failed") else f"cleanup failed: {exc}"
    return {
        "id": item["id"], "suite": item["suite"], "incident": item.get("incident"),
        "status": status, "reason": reason[:300], "steps": ctx.step_log,
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }


def reset_services(u: dict) -> list[str]:
    """Reset provider-fake and hr-fake; return warnings for services that could not be reset."""
    warnings = []
    for base, label in ((u["provider"], "provider-fake"), (u["hr"], "hr-fake")):
        try:
            status, _ = http("POST", f"{base}/admin/reset", label=label)
            if status != 200:
                warnings.append(f"{label} reset returned {status}")
        except Unreachable as exc:
            warnings.append(str(exc))
    return warnings


# --------------------------------------------------------------------------- report


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def rfc3339(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def git(*args: str) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else "unknown"


def build_report(results: list[dict], started: datetime, finished: datetime) -> dict:
    summary = {"pass": 0, "fail": 0, "error": 0}
    for r in results:
        summary[r["status"]] += 1
    return {
        "run_id": started.strftime("%Y-%m-%dT%H-%M-%SZ"),
        "started_at": rfc3339(started),
        "finished_at": rfc3339(finished),
        "git_sha": git("rev-parse", "HEAD"),
        "app_tree": git("rev-parse", "HEAD:app"),
        "summary": summary,
        "items": results,
    }


def console_line(r: dict) -> str:
    return f"{r['status'].upper():<5}  {r['id']}  ({r['incident'] or '-'})  {r['reason']}".rstrip()


# --------------------------------------------------------------------------- library entry points

BASELINES_DIR = EVALS_DIR / "baselines"
REPORTS_DIR = EVALS_DIR / "reports"


def run_all(only: set[str] | None = None, u: dict | None = None, on_result=None, on_warning=None) -> dict:
    """Load every item set, reset the fakes, run each item in file order and return the report dict.

    ``on_result(result)`` is called after each item (console progress); ``on_warning(text)`` for
    reset warnings. Raises ``OSError``/``ValueError``/``KeyError`` when the item files cannot load.
    """
    items = load_all(only)
    u = u or urls()
    started = utc_now()
    for warning in reset_services(u):
        if on_warning:
            on_warning(warning)
    results = []
    for item in items:
        result = run_item(item, u)
        results.append(result)
        if on_result:
            on_result(result)
    return build_report(results, started, utc_now())


def is_protected_path(path: Path | str) -> bool:
    """True when ``path`` resolves inside ``evals/baselines/`` (never written by any command)."""
    p = Path(path).resolve()
    base = BASELINES_DIR.resolve()
    return p == base or base in p.parents


def default_report_path(report: dict) -> Path:
    return REPORTS_DIR / f"run-{report['run_id']}.json"


def write_report(report: dict, path: Path | str) -> Path:
    """Write ``report`` as JSON to ``path``; refuses any path inside ``evals/baselines/``."""
    path = Path(path)
    if is_protected_path(path):
        raise PermissionError(f"refusing to write under {BASELINES_DIR.relative_to(REPO_ROOT)}/: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path
