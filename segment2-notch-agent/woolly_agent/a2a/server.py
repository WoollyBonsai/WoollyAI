"""A2A (Agent-to-Agent) Agent Card + stateful task server and Brain escalation client."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from ..agent.state_machine import AgentOrchestrator
from ..config import AgentConfig


class A2ATaskSubmit(BaseModel):
    prompt: str
    task_id: str | None = None
    metadata: dict[str, Any] = {}


class A2AApprovalReq(BaseModel):
    approved: bool


@dataclass(slots=True)
class A2ATaskRecord:
    task_id: str
    state: str  # "submitted" | "working" | "input-required" | "completed" | "failed"
    prompt: str
    created_at: str
    updated_at: str
    result_markdown: str = ""
    pending_confirm: dict[str, Any] | None = None
    tools_used: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_agent_card(cfg: AgentConfig) -> dict[str, Any]:
    return {
        "name": "Woolly Local Hand",
        "description": (
            "Offline-first local desktop assistant & guarded Linux execution hand on Fedora KDE Plasma 6. "
            "All shell actions are AST-inspected and gated by Woolly SafetyGate."
        ),
        "url": f"http://{cfg.a2a_host}:{cfg.a2a_port}",
        "version": "0.1.0",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": True,
        },
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/markdown"],
        "skills": [
            {
                "id": "guarded-linux-shell",
                "name": "Guarded Linux Shell & System Inspection",
                "description": "Runs Tier-0 inspection commands immediately and enforces interactive confirmation for Tier-1/Tier-2 actions.",
                "tags": ["linux", "fedora", "safety-gate", "git", "systemd"],
            },
            {
                "id": "local-memory",
                "name": "SQLite FTS5 Local Memory",
                "description": "Searches and stores persistent user notes and verified command recipes.",
                "tags": ["memory", "fts5", "offline"],
            },
        ],
    }


def create_a2a_app(cfg: AgentConfig, orchestrator: AgentOrchestrator) -> FastAPI:
    app = FastAPI(title="Woolly A2A Endpoint", version="0.1.0")
    tasks: dict[str, A2ATaskRecord] = {}
    approval_futures: dict[str, asyncio.Future[bool]] = {}

    @app.get("/.well-known/agent-card.json")
    def agent_card() -> dict[str, Any]:
        return build_agent_card(cfg)

    @app.post("/a2a/tasks")
    async def submit_task(req: A2ATaskSubmit) -> dict[str, Any]:
        tid = req.task_id or f"a2a_{uuid.uuid4().hex[:10]}"
        now = datetime.now(timezone.utc).isoformat()
        rec = A2ATaskRecord(
            task_id=tid,
            state="working",
            prompt=req.prompt,
            created_at=now,
            updated_at=now,
        )
        tasks[tid] = rec

        # Hook temporary confirmation callback for A2A `input-required` flow if caller didn't supply one
        orig_confirm = orchestrator.on_confirm

        async def _a2a_confirm(payload: dict[str, Any]) -> bool:
            if orig_confirm is not None:
                return await orig_confirm(payload)
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[bool] = loop.create_future()
            approval_futures[tid] = fut
            rec.state = "input-required"
            rec.pending_confirm = payload
            rec.updated_at = datetime.now(timezone.utc).isoformat()
            try:
                return await asyncio.wait_for(fut, timeout=120.0)
            except asyncio.TimeoutError:
                return False
            finally:
                approval_futures.pop(tid, None)
                rec.pending_confirm = None
                rec.state = "working"

        orchestrator.on_confirm = _a2a_confirm
        try:
            turn = await orchestrator.run_turn(req.prompt)
            rec.state = "failed" if turn.error and "LLM inference error" in turn.error else "completed"
            rec.result_markdown = turn.markdown
            rec.tools_used = turn.tools_used
            rec.error = turn.error
        except Exception as exc:
            rec.state = "failed"
            rec.error = str(exc)
        finally:
            orchestrator.on_confirm = orig_confirm
            rec.updated_at = datetime.now(timezone.utc).isoformat()

        return rec.to_dict()

    @app.get("/a2a/tasks/{task_id}")
    def get_task(task_id: str) -> dict[str, Any]:
        rec = tasks.get(task_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Task not found")
        return rec.to_dict()

    @app.post("/a2a/tasks/{task_id}/approve")
    def approve_task(task_id: str, body: A2AApprovalReq) -> dict[str, Any]:
        fut = approval_futures.get(task_id)
        if fut is None or fut.done():
            raise HTTPException(status_code=409, detail="Task is not awaiting input approval")
        fut.set_result(body.approved)
        return {"ok": True, "task_id": task_id, "approved": body.approved}

    return app


class A2ABrainClient:
    """Opt-in client to escalate a scoped task summary to an external A2A Brain (e.g. Antigravity)."""

    def __init__(self, endpoint_url: str, offline_only_lock: bool = True) -> None:
        self.endpoint_url = endpoint_url.rstrip("/")
        self.offline_only_lock = offline_only_lock

    async def escalate_task(self, user_prompt: str, local_failure_summary: str) -> str:
        if self.offline_only_lock:
            raise PermissionError("Brain escalation blocked: offline_only_lock is enabled.")
        scoped_prompt = (
            "Woolly Local Hand escalated this scoped task after local failures.\n"
            f"User request: {user_prompt}\n"
            f"Local failure context: {local_failure_summary}\n"
            "Provide a concise grounded response or safe next steps."
        )
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{self.endpoint_url}/a2a/tasks",
                json={"prompt": scoped_prompt},
            )
            resp.raise_for_status()
            data = resp.json()
        return str(data.get("result_markdown") or data.get("error") or "Brain completed without output.")
