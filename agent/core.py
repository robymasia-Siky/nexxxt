from __future__ import annotations

import json
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

from openai import OpenAI

from agent.config import AgentConfig
from agent.prompts import build_system_prompt, load_project_instructions
from agent.tools import ToolRegistry
from agent.tools.planning import PlanState

TOOL_CALL_TAG_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)


def estimate_message_tokens(msg: dict[str, Any]) -> int:
    """Conservative token estimator tuned for code/JSON (~2.3 chars/token + overhead)."""
    chars = len(str(msg.get("content", "") or ""))
    if msg.get("tool_calls"):
        chars += len(json.dumps(msg["tool_calls"], ensure_ascii=False))
    return int(chars / 2.3) + 12


def estimate_tokens(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> int:
    total = sum(estimate_message_tokens(m) for m in messages)
    if tools:
        total += int(len(json.dumps(tools, ensure_ascii=False)) / 2.8) + 64
    return total


def _parse_fallback_tool_calls(text: str) -> list[dict[str, Any]]:
    """Parse <tool_call>{...}</tool_call> blocks emitted as raw text by some local quants."""
    parsed: list[dict[str, Any]] = []
    for match in TOOL_CALL_TAG_RE.finditer(text):
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        name = payload.get("name")
        arguments = payload.get("arguments", {})
        if isinstance(name, str):
            parsed.append(
                {
                    "id": f"call_{uuid.uuid4().hex[:10]}",
                    "name": name,
                    "arguments": arguments if isinstance(arguments, dict) else {},
                }
            )
    return parsed


class CodingAgent:
    """Autonomous multi-step coding agent backed by an OpenAI-compatible local server."""

    def __init__(
        self,
        config: AgentConfig,
        on_event: Callable[[str, Any], None] | None = None,
        confirm_callback: Callable[[str, dict[str, Any]], bool] | None = None,
        read_only: bool = False,
        extensions: Any = None,
        mcp: Any = None,
        memory: Any = None,
        checkpoints: Any = None,
    ) -> None:
        self.config = config
        self.on_event = on_event or (lambda _kind, _data: None)
        self.confirm_callback = confirm_callback
        self.read_only = read_only
        self.extensions = extensions
        self.mcp = mcp
        self.memory = memory
        self.checkpoints = checkpoints
        self.stop_event = threading.Event()
        self._active_stream: Any = None
        self._touched_files: list[str] = []
        self.plan_state = PlanState()
        self.client = OpenAI(base_url=config.base_url, api_key=config.api_key)
        self.registry = ToolRegistry(
            config=config,
            plan_state=self.plan_state,
            subagent_runner=None if read_only else self._run_subagent,
            batch_subagent_runner=None if read_only else self._run_subagents_parallel,
            read_only=read_only,
            confirm_callback=confirm_callback,
            extensions=extensions,
            mcp=mcp,
            memory=memory,
            checkpoints=checkpoints,
            on_event=self.on_event,
        )
        self.messages: list[dict[str, Any]] = [self._build_system_message()]

    def request_stop(self) -> None:
        self.stop_event.set()
        stream = self._active_stream
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
        try:
            from agent.tools.shell import terminate_active_commands

            terminate_active_commands()
        except Exception:
            pass

    def _run_subagents_parallel(self, tasks: list[dict[str, Any]]) -> str:
        clean_tasks = [t for t in tasks if isinstance(t, dict) and t.get("role") and t.get("task")][:5]
        if not clean_tasks:
            return "Error: No valid subagent tasks provided."

        results: dict[int, str] = {}
        max_workers = min(len(clean_tasks), 4)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_map = {
                pool.submit(
                    self._run_subagent,
                    str(t["role"]),
                    str(t["task"]),
                    bool(t.get("read_only", False)),
                ): idx
                for idx, t in enumerate(clean_tasks)
            }
            for fut in as_completed(future_map):
                idx = future_map[fut]
                role = str(clean_tasks[idx]["role"])
                try:
                    results[idx] = f"### Subagent: {role}\n{fut.result()}"
                except Exception as exc:
                    results[idx] = f"### Subagent: {role}\nError: {exc}"

        return "\n\n".join(results[i] for i in sorted(results.keys()))

    def _context_md_path(self) -> Path:
        return self.config.workspace / "NEXXXT_CONTEXT.md"

    def _read_context_md_tail(self, max_chars: int = 3500) -> str:
        p = self._context_md_path()
        if not p.is_file():
            return ""
        try:
            txt = p.read_text(encoding="utf-8", errors="replace").strip()
            if not txt:
                return ""
            if len(txt) > max_chars:
                txt = "...(precedente in NEXXXT_CONTEXT.md)...\n" + txt[-max_chars:]
            return f"\n\nActive Context Ledger (NEXXXT_CONTEXT.md):\n{txt}"
        except OSError:
            return ""

    def _update_context_markdown(self, summary_text: str, mode: str) -> Path:
        """Persist cumulative work & compaction checkpoints into NEXXXT_CONTEXT.md in the workspace."""
        import time

        p = self._context_md_path()
        prev_history = ""
        if p.is_file():
            try:
                raw = p.read_text(encoding="utf-8", errors="replace")
                marker = "## Cronologia Compattazioni"
                if marker in raw:
                    prev_history = raw.split(marker, 1)[1].strip()
            except OSError:
                prev_history = ""

        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        new_entry = f"### Compattazione ({mode} · {stamp})\n{summary_text.strip()}"
        combined_history = (prev_history + "\n\n" + new_entry).strip() if prev_history else new_entry
        if len(combined_history) > 20000:
            combined_history = "...(troncato)...\n" + combined_history[-20000:]

        plan_lines = []
        for s in self.plan_state.steps:
            st = s.get("status", "pending")
            mark = "x" if st == "done" else ("~" if st == "in_progress" else " ")
            plan_lines.append(f"- [{mark}] {s.get('title', '')} ({st})")
        plan_block = "\n".join(plan_lines) if plan_lines else "- (nessun piano attivo)"

        files_block = "\n".join(f"- `{fp}`" for fp in self._touched_files[-40:]) if self._touched_files else "- (nessun file modificato registrato)"

        doc = (
            f"# NEXXXT Context Ledger\n\n"
            f"- **Workspace:** `{self.config.workspace}`\n"
            f"- **Ultimo aggiornamento:** {stamp}\n\n"
            f"## Piano Attuale\n{plan_block}\n\n"
            f"## File Modificati / Generati\n{files_block}\n\n"
            f"## Cronologia Compattazioni\n{combined_history}\n"
        )
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(doc, encoding="utf-8")
        except OSError:
            pass
        return p

    def _build_system_message(self) -> dict[str, Any]:
        extra = ""
        if not self.read_only:
            extra += load_project_instructions(self.config.workspace)
            if self.memory is not None:
                extra += self.memory.build_memory_prompt(self.config.workspace)
            if self.extensions is not None:
                extra += self.extensions.build_skills_prompt()
            extra += self._read_context_md_tail(max_chars=3200)
        return {
            "role": "system",
            "content": build_system_prompt(self.config.workspace, read_only=self.read_only, extra_instructions=extra),
        }

    def refresh_system_prompt(self) -> None:
        if self.messages and self.messages[0].get("role") == "system":
            self.messages[0] = self._build_system_message()

    def reset(self) -> None:
        self.plan_state = PlanState()
        self.registry.plan_state = self.plan_state
        self.messages = [self._build_system_message()]

    def get_token_usage(self, tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        used = estimate_tokens(self.messages, tools if tools is not None else self.registry.schemas())
        limit = self.config.context_limit
        trigger = int(limit * self.config.compact_threshold)
        return {"used": used, "limit": limit, "trigger": trigger, "percent": min(100, round(used * 100 / max(1, limit)))}

    def _safe_split_index(self, keep_recent: int) -> int:
        """Choose split index inside self.messages[1:] without breaking tool_call/tool pairs."""
        n = len(self.messages)
        if n <= keep_recent + 1:
            return 1
        split = n - keep_recent
        while split > 1 and self.messages[split].get("role") == "tool":
            split -= 1
        return split

    def _build_deterministic_summary(self, old_messages: list[dict[str, Any]]) -> str:
        lines: list[str] = []
        for m in old_messages[-12:]:
            role = m.get("role", "?")
            if role == "tool":
                continue
            content = str(m.get("content", "") or "").strip().replace("\n", " ")
            if content:
                lines.append(f"- [{role}] {content[:180]}")
        return "Summary of earlier conversation (auto-compacted):\n" + ("\n".join(lines) or "- (earlier context compacted)")

    def _summarize_messages(self, old_messages: list[dict[str, Any]]) -> str:
        transcript_parts: list[str] = []
        for m in old_messages:
            role = m.get("role", "unknown")
            content = str(m.get("content", "") or "")
            if role == "tool":
                content = content[:350]
            elif len(content) > 800:
                content = content[:800] + " ...[truncated]"
            tc = m.get("tool_calls")
            tc_note = ""
            if tc:
                names = [c.get("function", {}).get("name", "?") for c in tc]
                tc_note = f" [called: {', '.join(names)}]"
            transcript_parts.append(f"{role}{tc_note}: {content}")
        transcript = "\n".join(transcript_parts)
        if len(transcript) > 9000:
            transcript = transcript[-9000:]

        try:
            resp = self.client.chat.completions.create(
                model=self.config.model,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Summarize the following coding-agent conversation concisely so work can continue seamlessly. "
                            "Include: user goals, files created/modified (exact paths), key architectural decisions, "
                            "errors fixed, and current next steps. Keep it under 350 words."
                        ),
                    },
                    {"role": "user", "content": transcript},
                ],
                temperature=0.1,
                max_tokens=700,
            )
            summary = (resp.choices[0].message.content or "").strip()
            if summary:
                return f"[Auto-Compact Memory Summary]\n{summary}"
        except Exception:
            pass
        return self._build_deterministic_summary(old_messages)

    def compact(self, force: bool = False, tools: list[dict[str, Any]] | None = None, emergency: bool = False) -> dict[str, Any]:
        """Compact older messages when approaching the context limit (or emergency recovery on HTTP 400)."""
        active_tools = tools if tools is not None else self.registry.schemas()
        before = estimate_tokens(self.messages, active_tools)
        trigger = int(self.config.context_limit * self.config.compact_threshold)

        if not force and not emergency and before < trigger:
            return {"compacted": False, "before": before, "after": before, "limit": self.config.context_limit}

        keep = 2 if emergency else self.config.keep_recent_messages
        split = self._safe_split_index(keep)
        mode = "emergency" if emergency else "summary"
        summary_text = ""
        if split > 1:
            old_messages = self.messages[1:split]
            tail_messages = self.messages[split:]
            summary_text = (
                self._build_deterministic_summary(old_messages)
                if emergency
                else self._summarize_messages(old_messages)
            )
            ctx_path = self._update_context_markdown(summary_text, mode=mode)
            ledger_note = self._read_context_md_tail(max_chars=4500)
            self.messages = [
                self.messages[0],
                {
                    "role": "user",
                    "content": (
                        f"{summary_text}\n\n"
                        f"[Context saved to `{ctx_path.name}` — read it with `read_file` if you need full prior details.]"
                        f"{ledger_note}"
                    ),
                },
            ] + tail_messages

        # Aggressively prune oversized tool outputs if still close to or above trigger (or in emergency mode)
        after = estimate_tokens(self.messages, active_tools)
        if emergency or after >= trigger:
            cap = 800 if emergency else 1400
            for m in self.messages[1:-1]:
                if m.get("role") == "tool" and len(str(m.get("content", ""))) > cap:
                    raw = str(m["content"])
                    m["content"] = raw[: cap // 2] + "\n...[pruned by auto-compact]...\n" + raw[-(cap // 2) :]
            after = estimate_tokens(self.messages, active_tools)

        if emergency and after >= int(self.config.context_limit * 0.7):
            # Last resort: keep only system prompt + compact summary + last message
            summary = self._build_deterministic_summary(self.messages[1:-1])
            ctx_path = self._update_context_markdown(summary, mode="emergency-trim")
            ledger_note = self._read_context_md_tail(max_chars=3500)
            self.messages = [
                self.messages[0],
                {"role": "user", "content": f"{summary}\n[Full ledger: `{ctx_path.name}`]{ledger_note}"},
                self.messages[-1],
            ]
            after = estimate_tokens(self.messages, active_tools)

        if not self.read_only:
            self.refresh_system_prompt()

        self.on_event(
            "context_compact",
            {"before": before, "after": after, "limit": self.config.context_limit, "mode": mode},
        )
        return {"compacted": True, "before": before, "after": after, "limit": self.config.context_limit}

    def _trim_history(self) -> None:
        """Keep system prompt + compacted context safely inside the 16k limit."""
        self.compact(force=False)
        limit = self.config.max_history_messages
        if len(self.messages) <= limit + 1:
            return
        self.compact(force=True)

    def _run_subagent(self, role: str, task: str, read_only: bool) -> str:
        self.on_event("subagent_start", {"role": role, "read_only": read_only})
        sub_config = AgentConfig(
            base_url=self.config.base_url,
            api_key=self.config.api_key,
            model=self.config.model,
            workspace=self.config.workspace,
            temperature=self.config.temperature,
            max_tokens=self.config.max_tokens,
            max_iterations=15,
            max_history_messages=24,
            auto_approve=self.config.auto_approve,
            command_timeout=self.config.command_timeout,
        )
        sub = CodingAgent(
            config=sub_config,
            on_event=lambda kind, data: self.on_event(f"sub_{kind}", {"role": role, "payload": data}),
            confirm_callback=self.confirm_callback,
            read_only=read_only,
            extensions=self.extensions,
            mcp=self.mcp,
            memory=self.memory,
            checkpoints=self.checkpoints,
        )
        sub.stop_event = self.stop_event
        prompt = f"Role: {role}\nTask: {task}\nReturn a concise, evidence-backed summary."
        result = sub.run(prompt)
        self.on_event("subagent_done", {"role": role, "summary": result[:240]})
        return result

    def _reflect_and_learn(self, user_prompt: str, final_reply: str, tool_names: list[str]) -> None:
        """Auto-improve: extract 1-2 concise lessons after substantial tasks."""
        if self.memory is None or self.read_only or len(tool_names) < 2:
            return
        try:
            resp = self.client.chat.completions.create(
                model=self.config.model,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Extract 0 to 2 short, reusable technical lessons or user preferences from this completed task. "
                            "Return ONLY a JSON array of objects like "
                            '[{"scope":"global"|"project","lesson":"concise lesson"}]. '
                            "Return [] if nothing genuinely useful was learned."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Task: {user_prompt[:500]}\n"
                            f"Tools used: {', '.join(tool_names[-12:])}\n"
                            f"Outcome: {final_reply[:800]}"
                        ),
                    },
                ],
                temperature=0.1,
                max_tokens=220,
            )
            raw = (resp.choices[0].message.content or "").strip()
            start = raw.find("[")
            end = raw.rfind("]")
            if start == -1 or end == -1:
                return
            items = json.loads(raw[start : end + 1])
            learned = 0
            for it in items[:2]:
                if isinstance(it, dict) and it.get("lesson"):
                    scope = "project" if it.get("scope") == "project" else "global"
                    if self.memory.add_lesson(
                        text=str(it["lesson"]),
                        scope=scope,
                        workspace=self.config.workspace,
                        source="auto-improve",
                    ):
                        learned += 1
            if learned:
                self.on_event("memory_updated", {"learned": learned, **self.memory.summary(self.config.workspace)})
        except Exception:
            pass

    def _stream_completion(
        self,
        tools: list[dict[str, Any]],
        temperature_override: float | None = None,
    ) -> tuple[str, list[dict[str, Any]], bool]:
        """Stream token-by-token from Strata, collecting text and tool calls. Returns (content, tool_calls, stopped)."""
        content_parts: list[str] = []
        tc_map: dict[int, dict[str, str]] = {}
        stopped = False
        token_count = 0

        stream = self.client.chat.completions.create(
            model=self.config.model,
            messages=self.messages,
            tools=tools,
            tool_choice="auto",
            temperature=temperature_override if temperature_override is not None else self.config.temperature,
            max_tokens=self.config.max_tokens,
            stream=True,
        )

        # Compatibility fallback if a mock returns a single non-streaming completion
        if hasattr(stream, "choices"):
            msg = stream.choices[0].message
            txt = msg.content or ""
            calls = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in (msg.tool_calls or [])
            ]
            return txt, calls, False

        self._active_stream = stream
        try:
            for chunk in stream:
                if self.stop_event.is_set():
                    stopped = True
                    try:
                        stream.close()
                    except Exception:
                        pass
                    break
                if not getattr(chunk, "choices", None):
                    continue
                delta = chunk.choices[0].delta

                reasoning_piece = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
                if reasoning_piece:
                    token_count += 1
                    self.on_event("reasoning_delta", reasoning_piece)
                    if token_count % 5 == 1:
                        self.on_event("stream_heartbeat", {"tokens": token_count, "phase": "thinking"})

                piece = getattr(delta, "content", None)
                if piece:
                    token_count += 1
                    content_parts.append(piece)
                    self.on_event("assistant_delta", piece)
                    if token_count % 5 == 1:
                        self.on_event("stream_heartbeat", {"tokens": token_count, "phase": "writing"})

                delta_tcs = getattr(delta, "tool_calls", None)
                if delta_tcs:
                    token_count += 1
                    if token_count % 5 == 1:
                        self.on_event("stream_heartbeat", {"tokens": token_count, "phase": "tool_call"})
                    for dtc in delta_tcs:
                        idx = getattr(dtc, "index", 0) or 0
                        slot = tc_map.setdefault(
                            idx,
                            {"id": f"call_{uuid.uuid4().hex[:10]}", "name": "", "arguments": ""},
                        )
                        if getattr(dtc, "id", None):
                            slot["id"] = dtc.id
                        fn = getattr(dtc, "function", None)
                        if fn is not None:
                            if getattr(fn, "name", None):
                                slot["name"] += fn.name
                            if getattr(fn, "arguments", None):
                                slot["arguments"] += fn.arguments
        except Exception:
            if self.stop_event.is_set():
                stopped = True
            else:
                raise
        finally:
            self._active_stream = None

        assembled_calls = [
            {
                "id": tc_map[k]["id"],
                "type": "function",
                "function": {"name": tc_map[k]["name"], "arguments": tc_map[k]["arguments"]},
            }
            for k in sorted(tc_map.keys())
        ]
        return "".join(content_parts), assembled_calls, stopped

    def run(self, user_prompt: str) -> str:
        self.stop_event.clear()
        self.registry.on_event = self.on_event
        self.messages.append({"role": "user", "content": user_prompt})
        tools = self.registry.schemas()
        used_tools: list[str] = []
        recent_signatures: list[str] = []
        recent_outcomes: list[str] = []
        pivot_count = 0
        empty_retries = 0
        verify_nudges = 0
        plan_nudges = 0
        last_verify_failed = False
        consecutive_errors = 0
        steps_since_progress = 0
        temp_override: float | None = None

        for step_idx in range(self.config.max_iterations):
            if self.stop_event.is_set():
                self.on_event("assistant_message", "Generazione interrotta.")
                return "Generazione interrotta."

            # Keep system prompt prefix frozen during the loop to maximize Strata KV-cache hits
            self.compact(force=False, tools=tools)
            self.on_event("token_usage", self.get_token_usage(tools))

            cur_temp = temp_override
            temp_override = None
            try:
                content, raw_native_calls, stopped = self._stream_completion(tools, temperature_override=cur_temp)
            except Exception as exc:
                err_str = str(exc).lower()
                if ("context window" in err_str or "context length" in err_str or "no room to answer" in err_str) and not self.stop_event.is_set():
                    self.on_event("error", "Contesto pieno (128k) — eseguo Auto-Compact di emergenza e riprovo automaticamente...")
                    self.compact(force=True, tools=tools, emergency=True)
                    self.on_event("token_usage", self.get_token_usage(tools))
                    try:
                        content, raw_native_calls, stopped = self._stream_completion(tools)
                    except Exception as exc2:
                        err_msg = f"Errore dopo Auto-Compact di emergenza (step {step_idx + 1}): {exc2}"
                        self.on_event("error", err_msg)
                        self.on_event("assistant_message", f"**Stop per errore:** {err_msg}")
                        return err_msg
                else:
                    err_msg = f"Errore durante la chiamata a Strata/modello (step {step_idx + 1}): {exc}"
                    self.on_event("error", err_msg)
                    self.on_event("assistant_message", f"**Stop per errore:** {err_msg}")
                    return err_msg

            if stopped:
                partial = content.strip()
                msg_out = (partial + "\n\n*(generazione interrotta)*").strip()
                self.messages.append({"role": "assistant", "content": partial})
                self.on_event("assistant_message", msg_out)
                return msg_out

            assistant_record: dict[str, Any] = {"role": "assistant", "content": content}
            tool_invocations: list[dict[str, Any]] = []
            parse_errors: list[str] = []

            if raw_native_calls:
                assistant_record["tool_calls"] = raw_native_calls
                for tc in raw_native_calls:
                    raw_args = tc["function"]["arguments"] or "{}"
                    try:
                        parsed_args = json.loads(raw_args)
                        if not isinstance(parsed_args, dict):
                            raise ValueError("Tool arguments must be a JSON object")
                        parse_err = None
                    except (json.JSONDecodeError, ValueError) as exc:
                        parse_err = f"Tool '{tc['function']['name']}': argomenti JSON non validi o troncati ({exc})"
                        parse_errors.append(parse_err)
                        parsed_args = None
                    tool_invocations.append(
                        {
                            "id": tc["id"],
                            "name": tc["function"]["name"],
                            "arguments": parsed_args,
                            "parse_error": parse_err,
                        }
                    )
            else:
                fallback = _parse_fallback_tool_calls(content)
                if fallback:
                    tool_invocations = fallback

            if parse_errors:
                for pe in parse_errors:
                    self.on_event("error", pe)

            self.messages.append(assistant_record)

            if not tool_invocations:
                clean = TOOL_CALL_TAG_RE.sub("", content).strip()
                if not clean:
                    if empty_retries < 2 and not self.stop_event.is_set():
                        empty_retries += 1
                        self.on_event("error", f"Risposta vuota dallo stream — auto-ripristino (#{empty_retries})...")
                        self.messages.append(
                            {
                                "role": "user",
                                "content": (
                                    "You returned an empty response without calling a tool. "
                                    "Do NOT stop. Continue solving the task now with a concrete tool call or provide the final verified summary."
                                ),
                            }
                        )
                        continue
                    last_tool = used_tools[-1] if used_tools else "nessuno"
                    warn = (
                        f"**Il modello si è fermato senza risposta testuale** (step {step_idx + 1}, ultimo tool: `{last_tool}`). "
                        "Controlla gli errori in **Lavoro Live** o invia una richiesta per continuare."
                    )
                    self.on_event("error", warn)
                    self.on_event("assistant_message", warn)
                    return warn
                if last_verify_failed and verify_nudges < 3 and not self.stop_event.is_set():
                    verify_nudges += 1
                    self.on_event(
                        "error",
                        f"Build/verifica ancora in FAIL — forzo auto-correzione autonoma (#{verify_nudges})...",
                    )
                    self.messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Verification/build is still FAILING. Do NOT stop or report the error to the user. "
                                "Read the exact failing file and lines with `read_file`, fix the root cause with `edit_file`, "
                                "and re-run `auto_verify` until `VERIFY: PASS`."
                            ),
                        }
                    )
                    continue
                pending_plan = [
                    s for s in self.plan_state.steps if s.get("status") in {"pending", "in_progress"}
                ]
                if pending_plan and plan_nudges < 4 and not self.stop_event.is_set():
                    plan_nudges += 1
                    plan_summary = "; ".join(f"{s['title']} ({s['status']})" for s in pending_plan[:6])
                    self.on_event(
                        "error",
                        f"Piano non ancora completato ({len(pending_plan)} step rimanenti) — proseguo automaticamente...",
                    )
                    self.messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"Your active plan still has unfinished steps: {plan_summary}. "
                                "Do NOT stop here. Continue executing the next unfinished step now using tools, "
                                "and keep `update_plan` updated until all steps are `done`."
                            ),
                        }
                    )
                    continue
                empty_retries = 0
                self.on_event("assistant_message", clean)
                if len(used_tools) >= 2 and not self.stop_event.is_set():
                    self.on_event("stream_heartbeat", {"tokens": 0, "phase": "reflecting"})
                    self._reflect_and_learn(user_prompt, clean, used_tools)
                return clean

            for call_idx, call in enumerate(tool_invocations):
                if self.stop_event.is_set():
                    if raw_native_calls:
                        for rem in tool_invocations[call_idx:]:
                            self.messages.append(
                                {"role": "tool", "tool_call_id": rem["id"], "content": "Interrupted by user."}
                            )
                    self.on_event("assistant_message", "Generazione interrotta.")
                    return "Generazione interrotta."

                if call.get("parse_error"):
                    consecutive_errors += 1
                    steps_since_progress += 1
                    output = (
                        f"ERROR: {call['parse_error']}. "
                        "Do NOT execute invalid/truncated JSON. Retry with valid JSON; if writing a large file, "
                        "write a compact skeleton first with `write_file` and fill sections using `edit_file`. "
                        "If running Python code, write a `.py` file with `write_file` instead of `python -c`."
                    )
                    self.on_event("tool_result", {"name": call["name"], "output": output[:500]})
                    if raw_native_calls:
                        self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": output})
                    else:
                        self.messages.append({"role": "user", "content": f"[Tool Result: {call['name']}]\n{output}"})
                    if consecutive_errors >= 3:
                        consecutive_errors = 0
                        output += (
                            "\n\n[MANDATORY FORMAT RESET]: Your last 3 tool calls had invalid/truncated JSON. "
                            "Do NOT output long inline strings or huge files in one call. "
                            "Write a small `.py`/source file skeleton with `write_file` and edit incrementally."
                        )
                    continue

                if call["name"] == "run_command":
                    cmd_prefix = str(call["arguments"].get("command", "")).strip()[:80]
                    sig = f"run_command_prefix::{cmd_prefix}"
                else:
                    sig = f"{call['name']}::{json.dumps(call['arguments'], sort_keys=True, ensure_ascii=False)}"
                recent_signatures.append(sig)
                used_tools.append(call["name"])
                self.on_event("tool_call", {"name": call["name"], "arguments": call["arguments"]})

                # Detect stuck loops immediately on 2 identical calls in a row
                if len(recent_signatures) >= 2 and recent_signatures[-1] == recent_signatures[-2]:
                    temp_override = 0.45
                    cmd_str = str(call["arguments"].get("command", "")) if call["name"] == "run_command" else ""
                    inline_py_hint = (
                        " NEVER pass inline `python -c` inside `run_command`. "
                        "Write a `.py` script file with `write_file` and execute it with `python script.py`."
                        if ("python" in cmd_str and ("-c" in cmd_str or "\n" in cmd_str))
                        else ""
                    )
                    pivot_count += 1
                    hard_reset = pivot_count >= 3
                    temp_override = 0.65 if hard_reset else 0.45

                    # Autonomous self-correction pivot (never give up: escalate strategy until solved)
                    self.on_event("stream_heartbeat", {"tokens": 0, "phase": "reflecting"})
                    self.on_event(
                        "tool_result",
                        {
                            "name": "self_correction",
                            "output": (
                                f"Auto-correzione #{pivot_count} ({'RESET STRATEGIA COMPLETO' if hard_reset else 'analisi causa radice'}) "
                                f"su '{call['name']}'..."
                            ),
                        },
                    )
                    pending_plan = [
                        f"{s['title']} ({s['status']})"
                        for s in self.plan_state.steps
                        if s.get("status") in {"pending", "in_progress"}
                    ]
                    plan_ctx = f"\nActive unfinished plan steps: {', '.join(pending_plan[:5])}" if pending_plan else ""
                    outcomes_ctx = "\n".join(recent_outcomes[-3:]) if recent_outcomes else "(no prior tool output)"
                    try:
                        diag_resp = self.client.chat.completions.create(
                            model=self.config.model,
                            messages=[
                                {
                                    "role": "system",
                                    "content": (
                                        "You are a principal software engineer diagnosing why an autonomous agent just repeated the exact same failing tool call. "
                                        "You MUST NOT give up. Do NOT suggest repeating the same command. Reply concisely with:\n"
                                        "1. ROOT CAUSE: why the previous attempt failed or stalled (based on the actual tool output).\n"
                                        "2. NEXT ACTION: the exact DIFFERENT tool call or alternative library/approach to execute next "
                                        "(e.g. read_file on exact lines, search_files for real paths, or write_file + python script.py)."
                                        + (
                                            " HARD RESET: The previous approach failed 3+ times — ABANDON that approach completely and choose a simpler, guaranteed-working alternative."
                                            if hard_reset
                                            else ""
                                        )
                                        + inline_py_hint
                                    ),
                                },
                                {
                                    "role": "user",
                                    "content": (
                                        f"Original goal: {user_prompt[:500]}{plan_ctx}\n"
                                        f"Repeated tool: {call['name']}\n"
                                        f"Repeated args: {json.dumps(call['arguments'], ensure_ascii=False)[:800]}\n"
                                        f"Recent tool outputs:\n{outcomes_ctx}\n"
                                        "Diagnose the root cause and give the exact different next step."
                                    ),
                                },
                            ],
                            temperature=0.45,
                            max_tokens=450,
                        )
                        pivot_plan = (diag_resp.choices[0].message.content or "").strip()
                    except Exception:
                        pivot_plan = "Inspect the exact error/files using read_file or search_files instead of repeating the same command."

                    recent_signatures.clear()
                    consecutive_errors = 0
                    output = (
                        f"SELF-CORRECTION PIVOT #{pivot_count}: Blocked duplicate '{call['name']}' call.{inline_py_hint} "
                        f"Execute this root-cause fix right now:\n{pivot_plan}"
                    )
                else:
                    try:
                        output = self.registry.execute(call["name"], call["arguments"])
                    except Exception as exc:
                        output = f"ERROR executing tool '{call['name']}': {exc}"
                        self.on_event("error", output)
                    if output.startswith(("Error:", "ERROR", "BLOCKED", "VERIFY: FAIL")):
                        self.on_event("error", f"[{call['name']}] {output[:400]}")
                    is_error_output = output.startswith(("Error:", "ERROR", "BLOCKED", "VERIFY: FAIL")) or (
                        output.startswith("Exit code:") and not output.startswith("Exit code: 0")
                    )
                    if is_error_output:
                        consecutive_errors += 1
                    else:
                        consecutive_errors = 0

                    if not is_error_output and call["name"] in {"write_file", "edit_file", "auto_verify", "self_repair_patch"}:
                        steps_since_progress = 0
                    else:
                        steps_since_progress += 1

                    if not is_error_output and call["name"] in {"write_file", "edit_file", "self_repair_patch", "generate_image", "generate_video"}:
                        fp = str(call["arguments"].get("path") or call["arguments"].get("output_path") or "").strip()
                        if fp and fp not in self._touched_files:
                            self._touched_files.append(fp)

                    recent_outcomes.append(f"{call['name']} -> {output[:160]}")
                    if len(recent_outcomes) > 6:
                        recent_outcomes.pop(0)

                    # Force a strategy pivot immediately after 2 consecutive errors or 8 steps with no progress (never give up)
                    if (consecutive_errors >= 2 or steps_since_progress >= 8) and not self.stop_event.is_set():
                        pivot_count += 1
                        hard_reset = pivot_count >= 3
                        reason_tag = (
                            f"{consecutive_errors} errori consecutivi"
                            if consecutive_errors >= 2
                            else f"{steps_since_progress} step senza modifiche/progressi"
                        )
                        self.on_event("stream_heartbeat", {"tokens": 0, "phase": "reflecting"})
                        self.on_event(
                            "tool_result",
                            {
                                "name": "self_correction",
                                "output": (
                                    f"Auto-correzione #{pivot_count} ({reason_tag}"
                                    f"{' — RESET STRATEGIA' if hard_reset else ''}): analisi causa radice..."
                                ),
                            },
                        )
                        try:
                            diag_resp = self.client.chat.completions.create(
                                model=self.config.model,
                                messages=[
                                    {
                                        "role": "system",
                                        "content": (
                                            "You are a principal software engineer unsticking an autonomous coding agent. "
                                            "You MUST NOT give up. Reply concisely with:\n"
                                            "1. ROOT CAUSE: the exact reason the recent calls failed (wrong path, syntax, quoting, missing import, wrong API).\n"
                                            "2. NEXT ACTION: 1-2 concrete DIFFERENT steps (if guessing paths -> search_files once; if edit_file fails -> read_file exact 40 lines; "
                                            "if Python script needed -> write_file .py and run python script.py; if a library/method fails -> switch to an alternative library or minimal working implementation)."
                                            + (
                                                " HARD RESET: Previous attempts failed 3+ times — ABANDON the failing approach and switch to a completely different working method."
                                                if hard_reset
                                                else ""
                                            )
                                        ),
                                    },
                                    {
                                        "role": "user",
                                        "content": (
                                            f"Goal: {user_prompt[:500]}\n"
                                            f"Trigger: {reason_tag}\n"
                                            f"Recent tool outcomes:\n" + "\n".join(recent_outcomes[-4:])
                                        ),
                                    },
                                ],
                                temperature=0.65 if hard_reset else 0.45,
                                max_tokens=420,
                            )
                            pivot_hint = (diag_resp.choices[0].message.content or "").strip()
                        except Exception:
                            pivot_hint = (
                                "Stop repeating failing commands. Use search_files once to locate real paths, "
                                "read exact lines with read_file, or write a clean .py script with write_file."
                            )
                        consecutive_errors = 0
                        steps_since_progress = 0
                        output += f"\n\n[MANDATORY STRATEGY PIVOT #{pivot_count} — {reason_tag}]\n{pivot_hint}"

                    if call["name"] == "auto_verify":
                        last_verify_failed = output.startswith("VERIFY: FAIL")
                    elif call["name"] == "run_command":
                        cmd_str = str(call["arguments"].get("command", "")).lower()
                        if any(k in cmd_str for k in ("cmake --build", "msbuild", "pytest", "cargo test", "pluginval")):
                            last_verify_failed = not output.startswith("Exit code: 0")
                    if last_verify_failed and ("error c" in output.lower() or "fatal error" in output.lower()):
                        output += (
                            "\n\n[Autonomous Fix Directive: Inspect the exact file and line number above with `read_file`, "
                            "diagnose the type/syntax mismatch, fix it with `edit_file`, and re-verify.]"
                        )
                    if call["name"] in {"enable_local_extension", "install_github_extension"} and not output.startswith(("Error", "Cancelled")):
                        self.refresh_system_prompt()
                        tools = self.registry.schemas()
                max_tool_chars = 12000 if call["name"] == "inspect_image" else 5500
                if len(output) > max_tool_chars:
                    half = (max_tool_chars - 500) // 2
                    output = output[:half] + "\n... [output troncato per proteggere i 128k] ...\n" + output[-half:]
                self.on_event("tool_result", {"name": call["name"], "output": output[:500]})

                if raw_native_calls:
                    self.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": output,
                        }
                    )
                else:
                    self.messages.append(
                        {
                            "role": "user",
                            "content": f"[Tool Result: {call['name']}]\n{output}",
                        }
                    )

        last_tool = used_tools[-1] if used_tools else "nessuno"
        stop_msg = (
            f"**Fermato:** raggiunto il limite massimo di `{self.config.max_iterations}` step senza risposta finale "
            f"(ultimo tool eseguito: `{last_tool}`). Controlla il log in **Lavoro Live**."
        )
        self.on_event("error", stop_msg)
        self.on_event("assistant_message", stop_msg)
        return stop_msg
