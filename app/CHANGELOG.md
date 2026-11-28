# Changelog do assistente

## 2026-11-28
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
