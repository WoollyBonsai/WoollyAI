"""LLM client for llama-server enforcing strict JSON Schema / GBNF tool dispatch."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any

import httpx
from pydantic import BaseModel, Field


class AgentActionPlan(BaseModel):
    """Constrained output schema returned by Qwen3.5-9B via llama-server."""
    action: str = Field(..., pattern="^(tool_call|final_answer)$")
    tool_name: str = ""
    arguments_json: str = "{}"
    final_markdown: str = ""


# Strict GBNF grammar matching AgentActionPlan JSON so llama-server cannot emit free-form hallucinated tool syntax
AGENT_ACTION_GBNF = r'''
root   ::= "{" ws "\"action\":" ws action "," ws "\"tool_name\":" ws string "," ws "\"arguments_json\":" ws string "," ws "\"final_markdown\":" ws string ws "}"
action ::= "\"tool_call\"" | "\"final_answer\""
string ::= "\"" ( [^"\\] | "\\" (["\\/bfnrt] | "u" [0-9a-fA-F] [0-9a-fA-F] [0-9a-fA-F] [0-9a-fA-F]) )* "\""
ws     ::= [ \t\n\r]*
'''

AGENT_ACTION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["action", "tool_name", "arguments_json", "final_markdown"],
    "properties": {
        "action": {"type": "string", "enum": ["tool_call", "final_answer"]},
        "tool_name": {"type": "string"},
        "arguments_json": {"type": "string"},
        "final_markdown": {"type": "string"},
    },
}


def build_multimodal_user_message(text: str, image_data_url: str | None = None) -> dict[str, Any]:
    """Build OpenAI-compatible text or multimodal user message for `llama-server --mmproj`."""
    if not image_data_url:
        return {"role": "user", "content": text}
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": image_data_url}},
        ],
    }


class LLMClient(ABC):
    @abstractmethod
    async def plan_next_step(
        self,
        messages: list[dict[str, Any]],
        allowed_tools: list[str],
    ) -> AgentActionPlan:
        raise NotImplementedError


class LlamaServerClient(LLMClient):
    """Async client for local or Xeon-LAN `llama-server` with `--reasoning off` & schema constraints."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        model_name: str = "Qwen3.5-9B",
        reasoning_off: bool = True,
        temperature: float = 0.15,
        max_tokens: int = 1024,
        timeout_seconds: float = 60.0,
        use_gbnf_grammar: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.reasoning_off = reasoning_off
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_seconds = timeout_seconds
        self.use_gbnf_grammar = use_gbnf_grammar

    async def health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                r = await client.get(f"{self.base_url}/health")
                if r.status_code == 200:
                    return True
                # Ollama OpenAI-compatible server exposes /api/tags
                r2 = await client.get(f"{self.base_url}/api/tags")
                return r2.status_code == 200
        except Exception:
            return False

    async def plan_next_step(
        self,
        messages: list[dict[str, Any]],
        allowed_tools: list[str],
    ) -> AgentActionPlan:
        schema = dict(AGENT_ACTION_JSON_SCHEMA)
        schema["properties"] = dict(AGENT_ACTION_JSON_SCHEMA["properties"])
        schema["properties"]["tool_name"] = {
            "type": "string",
            "enum": ["", *allowed_tools],
        }

        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "woolly_agent_action",
                    "strict": True,
                    "schema": schema,
                },
            },
        }
        if self.reasoning_off:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
            if ":11434" in self.base_url:
                payload["think"] = False
        if self.use_gbnf_grammar:
            payload["grammar"] = AGENT_ACTION_GBNF

        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(f"{self.base_url}/v1/chat/completions", json=payload)
            resp.raise_for_status()
            data = resp.json()

        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        return AgentActionPlan.model_validate(parsed)


class MockLLMClient(LLMClient):
    """Deterministic scripted LLM client for automated testing."""

    def __init__(self, plans: list[AgentActionPlan]) -> None:
        self._plans = list(plans)
        self.calls: list[list[dict[str, str]]] = []

    async def plan_next_step(
        self,
        messages: list[dict[str, str]],
        allowed_tools: list[str],  # noqa: ARG002
    ) -> AgentActionPlan:
        self.calls.append(messages)
        if not self._plans:
            return AgentActionPlan(action="final_answer", final_markdown="Done.")
        return self._plans.pop(0)
