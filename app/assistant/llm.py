"""O único componente que fala com o provider."""

import httpx

from . import config, telemetry

_client = httpx.Client(
    base_url=config.PROVIDER_BASE_URL,
    headers={"Authorization": f"Bearer {config.PROVIDER_API_KEY}"},
    timeout=20.0,
)


def chat(messages: list[dict], personal: dict[str, str] | None = None) -> tuple[str, dict]:
    """Devolve o texto gerado e o objeto usage do provider. Conteúdo só vai ao trace em development."""
    with telemetry.span("llm.chat") as span:
        response = _client.post("/chat/completions", json={"model": config.CHAT_MODEL, "messages": messages})
        response.raise_for_status()
        body = response.json()
        # Saída do provider é dado: campo ausente ou nulo não derruba a resposta.
        text = body["choices"][0]["message"].get("content") or ""
        usage = body.get("usage") or {}
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.request.model", config.CHAT_MODEL)
        span.set_attribute("gen_ai.response.model", body.get("model") or config.CHAT_MODEL)
        span.set_attribute("gen_ai.usage.input_tokens", usage.get("prompt_tokens") or 0)
        span.set_attribute("gen_ai.usage.output_tokens", usage.get("completion_tokens") or 0)
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        span.set_attribute("gen_ai.usage.cache_read.input_tokens", cached)
        for index, message in enumerate(messages):  # 0: system, 1: user
            telemetry.capture(span, f"gen_ai.prompt.{index}.content", message["content"], personal)
        telemetry.capture(span, "gen_ai.completion", text, personal)
        return text, usage


def embed(texts: list[str]) -> list[list[float]]:
    with telemetry.span("llm.embed") as span:
        response = _client.post("/embeddings", json={"model": config.EMBEDDING_MODEL, "input": texts})
        response.raise_for_status()
        body = response.json()
        span.set_attribute("gen_ai.operation.name", "embeddings")
        span.set_attribute("gen_ai.request.model", config.EMBEDDING_MODEL)
        span.set_attribute("gen_ai.usage.input_tokens", (body.get("usage") or {}).get("prompt_tokens") or 0)
        data = sorted(body["data"], key=lambda item: item["index"])
        return [item["embedding"] for item in data]
