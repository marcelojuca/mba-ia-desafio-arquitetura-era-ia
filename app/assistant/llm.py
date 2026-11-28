import json

import httpx

from . import config, telemetry

_client = httpx.Client(
    base_url=config.PROVIDER_BASE_URL,
    headers={"Authorization": f"Bearer {config.PROVIDER_API_KEY}"},
    timeout=20.0,
)


def _messages_attr(messages: list[dict]) -> str:
    """GenAI semantic-convention message list (role + text parts) as a JSON string."""
    return json.dumps([{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]}
                       for m in messages], ensure_ascii=False)


def chat(messages: list[dict]) -> tuple[str, dict]:
    """Devolve o texto gerado e o objeto usage do provider."""
    with telemetry.stage(f"chat {config.CHAT_MODEL}",
                         **{"gen_ai.operation.name": "chat",
                            "gen_ai.system": "openai",
                            "gen_ai.request.model": config.CHAT_MODEL}) as span:
        if telemetry.capture_content():
            span.set_attribute("gen_ai.input.messages", _messages_attr(messages))
        response = _client.post("/chat/completions", json={"model": config.CHAT_MODEL, "messages": messages})
        response.raise_for_status()
        body = response.json()
        text = body["choices"][0]["message"]["content"]
        usage = body.get("usage", {})
        span.set_attribute("gen_ai.response.model", str(body.get("model") or config.CHAT_MODEL))
        span.set_attribute("gen_ai.usage.input_tokens", int(usage.get("prompt_tokens") or 0))
        span.set_attribute("gen_ai.usage.output_tokens", int(usage.get("completion_tokens") or 0))
        span.set_attribute("gen_ai.usage.cache_read.input_tokens",
                           int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0))
        if telemetry.capture_content():
            span.set_attribute("gen_ai.output.messages",
                               _messages_attr([{"role": "assistant", "content": text}]))
        return text, usage


def embed(texts: list[str]) -> list[list[float]]:
    with telemetry.stage("embedding",
                         **{"gen_ai.operation.name": "embeddings",
                            "gen_ai.system": "openai",
                            "gen_ai.request.model": config.EMBEDDING_MODEL}) as span:
        response = _client.post("/embeddings", json={"model": config.EMBEDDING_MODEL, "input": texts})
        response.raise_for_status()
        body = response.json()
        span.set_attribute("gen_ai.usage.input_tokens", int((body.get("usage") or {}).get("prompt_tokens") or 0))
        data = sorted(body["data"], key=lambda item: item["index"])
        return [item["embedding"] for item in data]
