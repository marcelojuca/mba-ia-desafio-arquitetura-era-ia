# Changelog do assistente

## 2026-11-28
- Hostile content defense (INC-05), outside the model: `POST /admin/documents` runs a content policy (`content_policy.check_document`) over title and content before anything is embedded or stored and rejects hostile documents with `422 {"detail": {"reason", "excerpt"}}`; reasons `html_comment` (invisible markup), `directive_to_assistant`, `instruction_override`, `credential_request` (sending verb + password/CPF/bank data/access token in one sentence) and `external_contact` (e-mail/URL/domain outside `CONTACT_DOMAIN_ALLOWLIST`, empty by default). Matching is accent- and case-insensitive. The seed validates the shipped base with the same policy and fails startup on a violation. Every model answer passes an output guard before cache and return: an answer mentioning or requesting credentials or pointing to an external contact becomes `Não encontrei essa informação nos documentos da sua empresa.` with empty sources, `origin: model`, and is never cached. Spans: `app.output_guard` / `app.guard_reason` on `ask`, `app.policy` / `app.policy_reason` on `knowledge.publish`. Legitimate documents keep the unchanged 200 response. Threat model in `docs/threat-model.md`.
- Knowledge consistency (INC-03): reindex removes the chunks of documents that no longer exist and lists them under `reindex.removed` in the publish/delete response (additive field). Each tenant has a knowledge version (SHA-256 of the sorted `doc_id:content_hash` lines of its documents) that is part of the cache scope, so any publish or delete that changes the documents makes the tenant's previously cached answers unreachable; their rows (other versions of that tenant) are deleted in the same transaction. Republishing identical content keeps the version and the cached answers. Publish embeds first and then writes document, chunks and purge in one transaction: when embedding fails it returns 502 `{"detail": "falha ao indexar o documento"}` and nothing changes. Delete removes document, chunks and stale cached answers in one transaction. Schema change (`knowledge_version` on `answer_cache` and `semantic_cache`): recreate the volume (`docker compose down -v`).
- Cache scope (INC-01): every cached answer is stored and looked up under a cache scope that starts with the tenant (`cache.Scope`). The exact key is the SHA-256 of the scope and the normalized question; `answer_cache` and `semantic_cache` carry `tenant_id`, and the semantic lookup filters by tenant before ordering by distance (threshold 0,92 unchanged). Same-tenant reuse is kept. Schema change: recreate the volume (`docker compose down -v`).
- Personal answers (INC-02): a question is personal when the request has an employee id and `hr.is_personal` matches (detection unchanged). Personal questions skip both cache lookups and both cache writes and are always built from current hr-fake data (`origin` `model`). When hr-fake is unreachable or fails, `/ask` returns 502 `{"detail": "sistema de RH indisponível"}` for personal questions only; the cache stage spans are still emitted with `app.cache.bypass=personal`.
- Prompt layout (INC-04): the static manual is the first `system` message, byte-identical across calls, so consecutive calls share a prefix of over 1,024 tokens again; `Data e hora atual: <ISO-8601 BRT>` moves to a second `system` message after it and is still sent on every call.
- Telemetry policy (INC-06): the app exports traces only to the OpenTelemetry Collector (`otel-collector`), which redacts CPF, `Salário:` lines and amounts with thousands separator in every environment before exporting to Jaeger.
- `/ask` traces have one span per stage (`cache.exact_lookup`, `embedding`, `cache.semantic_lookup`, `hr.get_employee`, `retrieval.search`, `chat gpt-fake-large`, `cache.store`); the model span carries GenAI attributes (`gen_ai.request.model`, `gen_ai.usage.*`).
- Content capture is decided by `APP_ENV` alone: only `development` records the question, the answer and the model messages (`gen_ai.input.messages`, `gen_ai.output.messages`); production records none. `app.employee_id`, `app.prompt` and `app.total_tokens` are no longer recorded.
- Data minimization: the employee block sent to the model no longer includes CPF and salary.

## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.

## 2026-07-20
- Cache semântico de respostas no pgvector: perguntas parecidas reaproveitam uma resposta já gerada (similaridade mínima de 0,92). Objetivo: reduzir custo e tempo de resposta.

## 2026-07-01
- Cache exato de respostas: a mesma pergunta não chama o modelo de novo.

## 2026-06-10
- O RH de cada empresa publica e revoga documentos pelo painel (`/admin/documents`), com reindexação automática.

## 2026-05-15
- Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte.

## 2026-05-02
- Lançamento do assistente para as duas primeiras empresas clientes: Padaria Estrela e Metalúrgica Boreal.
