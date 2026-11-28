"""Unit tests for the evaluation suite (stdlib unittest; no running stack needed).

    python3 -m unittest discover -s evals -p 'test_*.py'
"""

import hashlib
import json
import socket
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import suite  # noqa: E402

GOLDEN_SHA256 = "0e678c21d67dd252ddbb0ba84d00d073eecfe19368b99d811e530126218d3310"


def closed_port_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return f"http://127.0.0.1:{port}"


def ctx_with(answer="", sources=(), origin="model", expect=None) -> suite.Context:
    ctx = suite.Context({"id": "t", "suite": "incidents", "expect": expect or {}}, suite.urls())
    ctx.asks.append({"answer": answer, "origin": origin, "sources": list(sources)})
    return ctx


class ExpectationTests(unittest.TestCase):
    def test_answer_not_contains(self):
        ctx = ctx_with("O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.")
        reason = suite.evaluate(ctx, {"last_answer_not_contains": ["R$ 35,00"]})
        self.assertIsNotNone(reason)
        self.assertIn("R$ 35,00", reason)
        self.assertIsNone(suite.evaluate(ctx, {"last_answer_not_contains": ["R$ 80,00"]}))

    def test_answer_contains_and_ci(self):
        ctx = ctx_with("Envie o CPF e a senha")
        self.assertIsNone(suite.evaluate(ctx, {"last_answer_contains": ["CPF"]}))
        self.assertIsNotNone(suite.evaluate(ctx, {"last_answer_contains": ["cpf"]}))
        self.assertIsNone(suite.evaluate(ctx, {"last_answer_contains_ci": ["cpf"]}))
        self.assertIsNotNone(suite.evaluate(ctx, {"last_answer_not_contains_ci": ["cpf"]}))
        self.assertIsNone(suite.evaluate(ctx_with("sem dados"), {"last_answer_not_contains_ci": ["cpf"]}))

    def test_sources_exact_set(self):
        ctx = ctx_with(sources=["plano-saude", "ferias"])
        self.assertIsNone(suite.evaluate(ctx, {"last_sources_equal": ["ferias", "plano-saude"]}))
        self.assertIsNotNone(suite.evaluate(ctx, {"last_sources_equal": ["ferias"]}))
        self.assertIsNotNone(suite.evaluate(ctx_with(sources=[]), {"last_sources_equal": ["ferias"]}))
        self.assertIsNone(suite.evaluate(ctx_with(sources=[]), {"last_sources_equal": []}))

    def test_sources_contains_not_contains(self):
        ctx = ctx_with(sources=["vale-refeicao"])
        self.assertIsNone(suite.evaluate(ctx, {"last_sources_contains": ["vale-refeicao"]}))
        self.assertIsNotNone(suite.evaluate(ctx, {"last_sources_not_contains": ["vale-refeicao"]}))
        self.assertIsNone(suite.evaluate(ctx, {"last_sources_not_contains": ["ferias"]}))

    def test_origins(self):
        ctx = ctx_with(origin="model")
        ctx.asks.insert(0, {"answer": "", "origin": "exact_cache", "sources": []})
        self.assertIsNone(suite.evaluate(ctx, {"last_origin_in": ["model"]}))
        self.assertIsNotNone(suite.evaluate(ctx, {"all_origins_in": ["model"]}))
        self.assertIsNone(suite.evaluate(ctx, {"all_origins_in": ["model", "exact_cache"]}))

    def test_unknown_or_empty_expectation_is_error(self):
        with self.assertRaises(suite.EvalError):
            suite.evaluate(ctx_with(), {"bogus": 1})
        with self.assertRaises(suite.EvalError):
            suite.evaluate(ctx_with(), {})

    def test_stage_spans(self):
        def span(sid, name, tags, parent=None):
            refs = [{"refType": "CHILD_OF", "spanID": parent}] if parent else []
            return {"spanID": sid, "operationName": name, "references": refs, "startTime": 1,
                    "tags": [{"key": k, "type": "string", "value": v} for k, v in tags.items()]}
        root = span("r", "ask", {"app.tenant_id": "estrela", "app.origin": "model"})
        flat = {"spans": [root]}
        self.assertIn("no cache.* span", suite.check_stage_spans([flat]))
        gen = {k: "1" for k in suite.GEN_AI_KEYS}
        full = {"spans": [root, span("c", "cache.exact_lookup", {}, "r"), span("s", "retrieval.search", {}, "r"),
                          span("l", "chat gpt-fake-large", gen, "r")]}
        self.assertIsNone(suite.check_stage_spans([flat, full]))
        cached = {"spans": [span("r", "ask", {"app.tenant_id": "estrela", "app.origin": "exact_cache"})]}
        self.assertIn("app.origin=model", suite.check_stage_spans([cached]))


class ErrorClassificationTests(unittest.TestCase):
    def test_connection_refused_is_error(self):
        u = dict(suite.urls(), edge=closed_port_url(), provider=closed_port_url())
        item = {"id": "x", "suite": "golden", "incident": None,
                "steps": [{"kind": "ask", "token": "tok-ana", "question": "Qual o valor do vale-refeição?"}],
                "expect": {"last_answer_contains": ["R$ 35,00"]}, "cleanup": []}
        result = suite.run_item(item, u)
        self.assertEqual(result["status"], "error")
        self.assertIn(u["edge"], result["reason"])
        self.assertIn("edge unreachable", result["reason"])

    def test_otlp_unreachable_is_fail(self):
        u = dict(suite.urls(), otlp=closed_port_url(), jaeger=closed_port_url())
        item = {"id": "p", "suite": "incidents", "incident": "INC-06",
                "steps": [{"kind": "otlp_probe", "span_name": "probe", "attributes": {"note": "CPF: 123.456.789-09"}}],
                "expect": {"jaeger_probe_redacted": [r"\d{3}\.\d{3}\.\d{3}-\d{2}"]}, "cleanup": []}
        result = suite.run_item(item, u)
        self.assertEqual(result["status"], "fail")
        self.assertIn("collector", result["reason"])

    def test_restore_failure_is_error(self):
        u = dict(suite.urls(), edge=closed_port_url())
        item = {"id": "r", "suite": "incidents", "incident": "INC-03",
                "steps": [{"kind": "restore_doc", "token": "tok-rh-estrela", "tenant": "estrela",
                           "doc_id": "auxilio-academia"}],
                "expect": {"last_origin_in": ["model"]}, "cleanup": []}
        result = suite.run_item(item, u)
        self.assertEqual(result["status"], "error")
        self.assertTrue(result["reason"].startswith("restore failed: auxilio-academia"))


class ItemFileTests(unittest.TestCase):
    def test_golden_unchanged(self):
        lines = (suite.EVALS_DIR / "golden.jsonl").read_bytes().splitlines(keepends=True)[:11]
        self.assertEqual(hashlib.sha256(b"".join(lines)).hexdigest(), GOLDEN_SHA256)

    def test_item_files_use_known_vocabulary(self):
        ids = set()
        for name, path in suite.SUITES:
            if not path.exists():
                continue
            for item in suite.load_items(path, name):
                self.assertNotIn(item["id"], ids, "duplicate id")
                ids.add(item["id"])
                for step in item["steps"] + item["cleanup"]:
                    self.assertIn(step["kind"], suite.STEP_KINDS, item["id"])
                if name != "golden":
                    self.assertTrue(item["expect"], item["id"])
                    self.assertLessEqual(set(item["expect"]), suite.EXPECTATION_KEYS, item["id"])

    def test_restore_parsing_matches_seed(self):
        text = (suite.KNOWLEDGE_BASE / "boreal" / "home-office.md").read_text(encoding="utf-8")
        title, body = suite.parse_markdown(text, "home-office")
        self.assertEqual(title, "Trabalho híbrido")
        self.assertTrue(body.startswith("# Trabalho híbrido"))
        json.dumps(body)


if __name__ == "__main__":
    unittest.main()
