"""Explicit deterministic agent state machine enforcing schema, safety, loops, and grounding."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable

from pydantic import ValidationError

from ..llm.llama_client import AgentActionPlan, LLMClient
from ..memory.audit import AuditLogger
from ..memory.store import TieredMemoryStore
from ..memory.traces import TraceRecorder
from ..safety_gate import SafetyTier
from .tools import ToolRegistry


class AgentState(str, Enum):
    IDLE = "IDLE"
    LISTEN = "LISTEN"
    TRANSCRIBE = "TRANSCRIBE"
    PLAN = "PLAN"
    TOOL_CALL = "TOOL_CALL"
    SCHEMA_VALIDATE = "SCHEMA_VALIDATE"
    SAFETY_GATE = "SAFETY_GATE"
    EXECUTE = "EXECUTE"
    OBSERVE = "OBSERVE"
    VERIFY = "VERIFY"
    RESPOND = "RESPOND"


# Maps internal state machine phases to Notch UI visual states
UI_STATE_MAP: dict[AgentState, str] = {
    AgentState.IDLE: "idle",
    AgentState.LISTEN: "listening",
    AgentState.TRANSCRIBE: "thinking",
    AgentState.PLAN: "thinking",
    AgentState.TOOL_CALL: "tool_running",
    AgentState.SCHEMA_VALIDATE: "thinking",
    AgentState.SAFETY_GATE: "confirm_required",
    AgentState.EXECUTE: "tool_running",
    AgentState.OBSERVE: "thinking",
    AgentState.VERIFY: "thinking",
    AgentState.RESPOND: "responding",
}


@dataclass(slots=True)
class TurnResult:
    request_id: str
    markdown: str
    tools_used: list[dict[str, Any]] = field(default_factory=list)
    state_history: list[str] = field(default_factory=list)
    escalated_to_brain: bool = False
    error: str | None = None


ConfirmCallback = Callable[[dict[str, Any]], Awaitable[bool | tuple[bool, str | None]]]
EventCallback = Callable[[dict[str, Any]], Awaitable[None]]
BrainEscalationCallback = Callable[[str, str], Awaitable[str]]


class AgentOrchestrator:
    """Deterministic anti-hallucination local agent loop."""

    def __init__(
        self,
        llm: LLMClient,
        tools: ToolRegistry,
        memory: TieredMemoryStore,
        audit: AuditLogger,
        max_steps: int = 6,
        offline_only_lock: bool = True,
        consecutive_failures_trigger: int = 2,
        on_event: EventCallback | None = None,
        on_confirm: ConfirmCallback | None = None,
        on_brain_escalate: BrainEscalationCallback | None = None,
        trace_recorder: TraceRecorder | None = None,
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.memory = memory
        self.audit = audit
        self.max_steps = max_steps
        self.offline_only_lock = offline_only_lock
        self.consecutive_failures_trigger = consecutive_failures_trigger
        self.on_event = on_event
        self.on_confirm = on_confirm
        self.on_brain_escalate = on_brain_escalate
        self.trace_recorder = trace_recorder
        self.state = AgentState.IDLE
        self.mode = "offline_local"
        self.brain_provider = "none"

    async def _transition(self, new_state: AgentState, status_text: str, history: list[str]) -> None:
        self.state = new_state
        history.append(new_state.value)
        if self.on_event is not None:
            await self.on_event({
                "type": "state_changed",
                "state": UI_STATE_MAP[new_state],
                "mode": self.mode,
                "brain_provider": self.brain_provider,
                "status_text": status_text,
                "offline_only_lock": self.offline_only_lock,
            })

    def _build_system_prompt(self, user_text: str) -> str:
        snippets = self.memory.search(user_text, limit=4)
        mem_block = "\n".join(f"- [{s.kind}] {s.title}: {s.content[:280]}" for s in snippets) or "(none)"
        open_todos = self.memory.list_todos(include_done=False, limit=5)
        todo_block = "\n".join(f"- [{t.priority}] {t.title} ({t.todo_id})" for t in open_todos) or "(none)"
        cwd = str(self.tools.default_cwd)
        return (
            "You are Woolly Local Hand, a smart, concise offline Fedora KDE assistant.\n"
            f"Default working directory (cwd): {cwd} (never invent '/home/user').\n"
            "Tool routing & memory intelligence:\n"
            "- Time, date, battery % / battery level, RAM, swap, disk, CPU load -> `system_monitor` (`{}`). Always distinguish RAM vs SSD disk; never run sudo just to check battery.\n"
            "- Personal facts, hardware/IP preferences, work style, or 'remember X' -> save permanently via `memory_save` (kind='note' or 'recipe' for reusable commands). NEVER save one-off status checks.\n"
            "- Tasks, reminders, deadlines, 'add todo' / 'what's on my list' -> `todo_manage` (`add`, `list`, `complete`, `delete`).\n"
            "- Recall personal profile, notes, repo docs, or past recipes -> `rag_search`.\n"
            "- Unsure about flags or syntax of an installed Linux command -> `inspect_cli_help` BEFORE running it.\n"
            "- Out-of-scope live search -> `web_search` (blocked if offline_only_lock=true).\n"
            "- Inspect active desktop/window/widgets -> `desktop_observe` (`{\"mode\":\"auto\"}`).\n"
            "- Click/type/hotkey/scroll in GUI apps -> `desktop_observe` first, then `gui_action` (`click_element`, `type_text`, `hotkey`, `scroll`). Always pause and confirm with the user before clicking Send/Submit on Gmail, WhatsApp, or any message.\n"
            "- Screenshot & copy image to clipboard -> `screenshot_capture` (`{\"copy_to_clipboard\": true}`).\n"
            "- Open apps, URLs, folders, files -> `open_item` (`target`, `kind`: `auto`/`app`/`file`/`url`).\n"
            "- Read PDF, DOCX, TXT, Markdown, or log files -> `read_document`.\n"
            "- Check/submit/cancel CUPS print jobs -> `print_manage`; power profile or lock screen -> `power_manage`.\n"
            "- Complex multi-file refactors or hard coding tasks -> `ask_brain` (`provider`: `'agy_cli'` / `'claude_code'` / `'auto'`, requires offline_only_lock=false & confirmation).\n"
            "- Clipboard read/write -> `clipboard_manage`; git -> `git_inspect`; Linux commands/sudo -> `shell_exec`; files -> `fs_read`/`fs_list`/`fs_write`.\n"
            "Formatting rules:\n"
            "1. When `action` is `tool_call`, set `final_markdown` to `\"\"`.\n"
            "2. NEVER invent output; report exact tool observations or denials honestly.\n"
            "3. When `action` is `final_answer`, set `tool_name` to `\"\"`, `arguments_json` to `\"{}\"` and keep prose brief and natural for spoken TTS.\n"
            f"Registered tools:\n{self.tools.tool_descriptions_text()}\n"
            f"Open todos ({len(open_todos)}):\n{todo_block}\n"
            f"Matching RAG context:\n{mem_block}\n"
            "Respond strictly in the JSON schema."
        )

    async def run_turn(self, user_text: str, transcribed_from_voice: bool = False) -> TurnResult:
        request_id = f"turn_{uuid.uuid4().hex[:8]}"
        history: list[str] = []
        tools_used: list[dict[str, Any]] = []
        seen_calls: set[str] = set()
        consecutive_failures = 0
        last_tool_error: str | None = None
        any_denial = False

        self.mode = "offline_local"
        self.brain_provider = "none"
        self.audit.record("prompt_received", {
            "request_id": request_id,
            "voice": transcribed_from_voice,
            "text": user_text,
            "offline_only_lock": self.offline_only_lock,
        })

        messages: list[dict[str, str]] = [
            {"role": "system", "content": self._build_system_prompt(user_text)},
            {"role": "user", "content": user_text},
        ]

        final_md = ""
        escalated = False

        for step in range(1, self.max_steps + 1):
            await self._transition(AgentState.PLAN, f"Planning step {step}/{self.max_steps}...", history)
            try:
                plan: AgentActionPlan = await self.llm.plan_next_step(messages, self.tools.tool_names)
            except Exception as exc:
                last_tool_error = f"LLM inference error: {exc}"
                self.audit.record("llm_error", {"request_id": request_id, "error": str(exc)})
                break

            if plan.action == "final_answer":
                await self._transition(AgentState.VERIFY, "Verifying grounded answer...", history)
                final_md = plan.final_markdown.strip() or "Done."
                break

            # TOOL_CALL -> SCHEMA_VALIDATE
            await self._transition(AgentState.TOOL_CALL, f"Preparing {plan.tool_name}...", history)
            await self._transition(AgentState.SCHEMA_VALIDATE, f"Validating {plan.tool_name} arguments...", history)
            try:
                parsed_args = self.tools.validate_args(plan.tool_name, plan.arguments_json)
            except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                consecutive_failures += 1
                last_tool_error = f"Schema validation rejected '{plan.tool_name}': {exc}"
                messages.append({"role": "assistant", "content": plan.model_dump_json()})
                messages.append({"role": "user", "content": f"TOOL_SCHEMA_ERROR: {last_tool_error}"})
                self.audit.record("schema_error", {"request_id": request_id, "tool": plan.tool_name, "error": str(exc)})
                continue

            # Loop-repeat detection
            call_sig = f"{plan.tool_name}:{parsed_args.model_dump_json()}"
            if call_sig in seen_calls:
                last_tool_error = f"Loop breaker: repeated identical call to '{plan.tool_name}' stopped."
                self.audit.record("loop_detected", {"request_id": request_id, "signature": call_sig})
                break
            seen_calls.add(call_sig)

            # SAFETY_GATE
            decision = self.tools.assess_safety(plan.tool_name, parsed_args)
            approved = True
            sudo_password: str | None = None
            if decision.tier > SafetyTier.TIER_0_AUTO:
                await self._transition(AgentState.SAFETY_GATE, f"Awaiting confirmation ({decision.risk_label})", history)
                confirm_payload = {
                    "type": "confirm_required",
                    "request_id": f"req_{uuid.uuid4().hex[:8]}",
                    "kind": "shell_safety",
                    "tier": int(decision.tier),
                    "risk_label": decision.risk_label,
                    "reason": decision.reason,
                    "command": decision.command,
                    "cwd": decision.cwd,
                    "explanation": decision.explanation,
                    "requires_password": decision.requires_elevation,
                }
                if self.on_confirm is None:
                    approved = False
                else:
                    res_confirm = await self.on_confirm(confirm_payload)
                    if isinstance(res_confirm, tuple):
                        approved, sudo_password = bool(res_confirm[0]), res_confirm[1]
                    else:
                        approved = bool(res_confirm)

            self.audit.record("safety_decision", {
                "request_id": request_id,
                "tool": plan.tool_name,
                "command": decision.command,
                "cwd": decision.cwd,
                "tier": int(decision.tier),
                "reason": decision.reason,
                "approved": approved,
            })

            if not approved:
                sudo_password = None
                any_denial = True
                last_tool_error = f"User denied {decision.risk_label} action: `{decision.command}`."
                tools_used.append({"name": plan.tool_name, "tier": int(decision.tier), "exit_code": -1, "denied": True})
                messages.append({"role": "assistant", "content": plan.model_dump_json()})
                messages.append({"role": "user", "content": f"TOOL_DENIED: {last_tool_error}. Do not retry; inform the user."})
                continue

            # EXECUTE
            await self._transition(AgentState.EXECUTE, f"Running `{decision.command[:48]}`...", history)
            exec_res = None
            try:
                exec_res = await self.tools.execute(
                    plan.tool_name, parsed_args, decision, sudo_password=sudo_password
                )
            except Exception as exc:
                consecutive_failures += 1
                last_tool_error = f"Execution exception in {plan.tool_name}: {exc}"
                tools_used.append({"name": plan.tool_name, "tier": int(decision.tier), "exit_code": 1})
                self.audit.record("tool_executed", {
                    "request_id": request_id,
                    "tool": plan.tool_name,
                    "tier": int(decision.tier),
                    "exit_code": 1,
                    "error": str(exc),
                })
                messages.append({"role": "assistant", "content": plan.model_dump_json()})
                messages.append({"role": "user", "content": f"TOOL_ERROR: {last_tool_error}"})
            finally:
                sudo_password = None

            if exec_res is not None:
                # OBSERVE
                await self._transition(AgentState.OBSERVE, f"Observed exit code {exec_res.exit_code}", history)
                tools_used.append({
                    "name": plan.tool_name,
                    "tier": int(decision.tier),
                    "exit_code": exec_res.exit_code,
                })
                self.audit.record("tool_executed", {
                    "request_id": request_id,
                    "tool": plan.tool_name,
                    "tier": int(decision.tier),
                    "exit_code": exec_res.exit_code,
                    "truncated": exec_res.truncated,
                })

                if exec_res.ok:
                    consecutive_failures = 0
                    last_tool_error = None
                    obs = f"TOOL_OK (exit 0)\nSTDOUT:\n{exec_res.stdout}"
                else:
                    consecutive_failures += 1
                    last_tool_error = f"{plan.tool_name} failed (exit {exec_res.exit_code}): {exec_res.stderr or exec_res.stdout}"
                    obs = f"TOOL_FAILED (exit {exec_res.exit_code})\nSTDERR:\n{exec_res.stderr}\nSTDOUT:\n{exec_res.stdout}"

                messages.append({"role": "assistant", "content": plan.model_dump_json()})
                messages.append({"role": "user", "content": obs})

            # Opt-in Brain escalation check (NEVER silent, strictly blocked if offline_only_lock=True)
            if (
                consecutive_failures >= self.consecutive_failures_trigger
                and not self.offline_only_lock
                and self.on_brain_escalate is not None
                and self.on_confirm is not None
            ):
                await self._transition(AgentState.SAFETY_GATE, "Confirm Brain escalation?", history)
                esc_ok = await self.on_confirm({
                    "type": "confirm_required",
                    "request_id": f"esc_{uuid.uuid4().hex[:8]}",
                    "kind": "brain_escalation",
                    "tier": 1,
                    "risk_label": "OPT-IN BRAIN ESCALATION",
                    "reason": f"{consecutive_failures} consecutive local failures occurred.",
                    "command": "Escalate scoped task summary to external Brain (Antigravity / Claude Code)",
                    "cwd": str(self.tools.default_cwd),
                    "explanation": "Sends only a scoped summary of this task to the configured external Brain.",
                })
                if esc_ok:
                    esc_approved = esc_ok[0] if isinstance(esc_ok, tuple) else bool(esc_ok)
                else:
                    esc_approved = False
                self.audit.record("brain_escalation_prompt", {
                    "request_id": request_id,
                    "approved": esc_approved,
                })
                if esc_approved:
                    self.mode = "brain_escalated"
                    self.brain_provider = "antigravity"
                    escalated = True
                    await self._transition(AgentState.PLAN, "Brain escalated...", history)
                    final_md = await self.on_brain_escalate(user_text, last_tool_error or "")
                    break

        if not final_md:
            await self._transition(AgentState.VERIFY, "Verifying grounded fallback...", history)
            if any_denial or last_tool_error:
                final_md = f"Stopped without completing: {last_tool_error}"
            else:
                final_md = f"Reached max loop steps ({self.max_steps}) without a final answer."

        await self._transition(AgentState.RESPOND, "Ready", history)
        turn_ok = (not any_denial) and (not last_tool_error or escalated) and ("Stopped" not in final_md)
        if self.trace_recorder is not None:
            self.trace_recorder.record_turn(
                request_id=request_id,
                user_text=user_text,
                messages=messages,
                tools_used=tools_used,
                final_markdown=final_md,
                ok=turn_ok,
            )
        if self.on_event is not None:
            await self.on_event({
                "type": "response_done",
                "request_id": request_id,
                "markdown": final_md,
                "tools_used": tools_used,
                "error": last_tool_error if (any_denial or not escalated and "Stopped" in final_md) else None,
            })

        return TurnResult(
            request_id=request_id,
            markdown=final_md,
            tools_used=tools_used,
            state_history=history,
            escalated_to_brain=escalated,
            error=last_tool_error if any_denial else None,
        )
