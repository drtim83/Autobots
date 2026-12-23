"""Dual-Brain LLM Router supporting local llama.cpp and Google Gemini API."""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

import certifi
import httpx

from .config import ConfigManager
from .llama_manager import LlamaManager

# Official Gemini dummy validator bypass for functionCall parts originating from
# non-Gemini providers (e.g. local llama.cpp) or history lacking thought_signatures.
_SKIP_THOUGHT_SIGNATURE = b"skip_thought_signature_validator"


@dataclass
class ToolCallRequest:
    id: str
    name: str
    arguments: dict[str, Any]
    thought_signature: bytes | None = None


@dataclass
class LLMResponse:
    text: str
    model_used: str
    provider: str  # "local" | "gemini"
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    raw_usage: dict[str, Any] = field(default_factory=dict)


def _extract_json_tool_calls(text: str, valid_tool_names: set[str]) -> tuple[str, list[ToolCallRequest]]:
    """Fallback parser for small local GGUFs that emit JSON or XML tool blocks in plain text."""
    calls: list[ToolCallRequest] = []
    cleaned = text
    patterns = [
        re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL),
        re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL),
    ]
    for pattern in patterns:
        for match in pattern.finditer(cleaned):
            try:
                obj = json.loads(match.group(1))
                name = obj.get("tool") or obj.get("name")
                args = obj.get("arguments") or obj.get("args") or {}
                if isinstance(name, str) and name in valid_tool_names and isinstance(args, dict):
                    calls.append(ToolCallRequest(id=f"tc_{uuid.uuid4().hex[:8]}", name=name, arguments=args))
                    cleaned = cleaned.replace(match.group(0), "").strip()
            except Exception:
                continue

    if not calls:
        for raw_candidate in [cleaned.strip(), *[ln.strip() for ln in cleaned.splitlines() if ln.strip().startswith("{")]]:
            if not (raw_candidate.startswith("{") and raw_candidate.endswith("}")):
                continue
            try:
                obj = json.loads(raw_candidate)
                name = obj.get("tool") or obj.get("name")
                args = obj.get("arguments") or obj.get("args") or {}
                if isinstance(name, str) and name in valid_tool_names and isinstance(args, dict):
                    calls.append(ToolCallRequest(id=f"tc_{uuid.uuid4().hex[:8]}", name=name, arguments=args))
                    cleaned = cleaned.replace(raw_candidate, "").strip()
                    break
            except Exception:
                continue
    return cleaned, calls


class LLMRouter:
    """Routes chat completions between local llama-server (with 8 GB RAM lock) and Gemini."""

    def __init__(self, cfg_mgr: ConfigManager, llama_mgr: LlamaManager) -> None:
        self.cfg_mgr = cfg_mgr
        self.llama_mgr = llama_mgr
        # Critical 8 GB Apple Silicon guardrail: serialize local llama-server calls
        self._local_semaphore = asyncio.Semaphore(1)

    async def choose_provider(
        self,
        policy: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        has_media: bool = False,
        is_heartbeat: bool = False,
        gemini_tier: str = "flash",
    ) -> tuple[str, str]:
        """Decide (provider, model_label) from policy and request shape."""
        if self.cfg_mgr.config.lock_local_llm:
            return ("local", "local/llama.cpp")

        gemini_ready = bool(self.cfg_mgr.get_secret("GEMINI_API_KEY"))
        local_ready = await self.llama_mgr.is_healthy()
        gemini_model = (
            self.cfg_mgr.config.default_gemini_pro
            if gemini_tier == "pro"
            else self.cfg_mgr.config.default_gemini_flash
        )

        p = (policy or "auto").lower()
        if p == "local":
            return ("local", "local/llama.cpp")
        if p in ("gemini", "flash", "pro"):
            if p == "pro":
                tier_model = self.cfg_mgr.config.default_gemini_pro
            elif p == "flash":
                tier_model = self.cfg_mgr.config.default_gemini_flash
            else:
                tier_model = gemini_model
            return ("gemini", tier_model)
        if p == "fallback":
            if local_ready:
                return ("local", "local/llama.cpp")
            if gemini_ready:
                return ("gemini", gemini_model)
            return ("local", "local/llama.cpp")

        # "auto" hybrid smart routing
        if has_media and gemini_ready:
            return ("gemini", gemini_model)
        if is_heartbeat and local_ready:
            return ("local", "local/llama.cpp")

        total_chars = sum(len(str(m.get("content", ""))) for m in messages)
        needs_heavy_reasoning = total_chars > 6000 or (tools and len(tools) > 4)
        if needs_heavy_reasoning and gemini_ready:
            return ("gemini", gemini_model)
        if local_ready:
            return ("local", "local/llama.cpp")
        if gemini_ready:
            return ("gemini", gemini_model)
        raise RuntimeError(
            "No LLM backend is available. Start llama-server or add GEMINI_API_KEY in Setup."
        )

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        policy: str = "auto",
        gemini_tier: str = "flash",
        has_media: bool = False,
        media_parts: list[dict[str, Any]] | None = None,
        is_heartbeat: bool = False,
        temperature: float = 0.4,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        provider, model_name = await self.choose_provider(
            policy=policy,
            messages=messages,
            tools=tools,
            has_media=has_media,
            is_heartbeat=is_heartbeat,
            gemini_tier=gemini_tier,
        )
        try:
            if provider == "local":
                if not await self.llama_mgr.is_healthy():
                    try:
                        await self.llama_mgr.start()
                    except Exception as exc:
                        raise RuntimeError(
                            f"Local llama-server could not start automatically: {exc}. "
                            "Select or download a local GGUF model in the Models page."
                        ) from exc
                if max_tokens is None and not is_heartbeat:
                    return await self._call_local(messages, tools or [], temperature)
                return await self._call_local(
                    messages,
                    tools or [],
                    temperature,
                    max_tokens=max_tokens,
                    disable_thinking=is_heartbeat,
                )
            return await self._call_gemini(
                messages, tools or [], model_name, media_parts or [], temperature
            )
        except Exception:
            # Automatic fallback if policy allows (never fall back to Gemini when locked to local)
            if not self.cfg_mgr.config.lock_local_llm and policy in ("auto", "fallback"):
                other = "gemini" if provider == "local" else "local"
                if other == "gemini" and self.cfg_mgr.get_secret("GEMINI_API_KEY"):
                    fallback_model = self.cfg_mgr.config.default_gemini_flash
                    return await self._call_gemini(
                        messages, tools or [], fallback_model, media_parts or [], temperature
                    )
                if other == "local" and await self.llama_mgr.is_healthy():
                    if max_tokens is None and not is_heartbeat:
                        return await self._call_local(messages, tools or [], temperature)
                    return await self._call_local(
                        messages,
                        tools or [],
                        temperature,
                        max_tokens=max_tokens,
                        disable_thinking=is_heartbeat,
                    )
            raise

    async def _call_local(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        temperature: float,
        max_tokens: int | None = None,
        disable_thinking: bool = False,
    ) -> LLMResponse:
        cfg = self.cfg_mgr.config
        url = f"http://{cfg.llama_host}:{cfg.llama_port}/v1/chat/completions"

        system_chunks: list[str] = []
        non_system_messages: list[dict[str, Any]] = []
        for m in messages:
            role = m["role"]
            if role == "system":
                txt = str(m.get("content") or "").strip()
                if txt:
                    system_chunks.append(txt)
            elif role == "tool":
                non_system_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": m.get("tool_call_id", "tc_0"),
                        "content": str(m.get("content", "")),
                    }
                )
            elif role == "assistant" and m.get("tool_calls"):
                non_system_messages.append(
                    {
                        "role": "assistant",
                        "content": m.get("content") or "",
                        "tool_calls": [
                            {
                                "id": tc["id"],
                                "type": "function",
                                "function": {
                                    "name": tc["name"],
                                    "arguments": json.dumps(tc.get("arguments", {})),
                                },
                            }
                            for tc in m["tool_calls"]
                        ],
                    }
                )
            else:
                non_system_messages.append({"role": role, "content": str(m.get("content", ""))})

        effective_max_tokens = max_tokens or 1024
        tools_chars = len(json.dumps(tools)) if tools else 0
        budget_chars = max(2500, int((cfg.llama_ctx_size - effective_max_tokens) * 3.0) - tools_chars)
        system_text = "\n\n".join(system_chunks)
        max_sys_chars = max(1500, budget_chars // 2)
        if len(system_text) > max_sys_chars:
            system_text = system_text[:max_sys_chars].rstrip() + "\n...[trimmed]"

        def _msg_chars(msg: dict[str, Any]) -> int:
            base = len(str(msg.get("content") or ""))
            if msg.get("tool_calls"):
                base += len(json.dumps(msg["tool_calls"]))
            return base

        last_user_idx = -1
        for idx, msg in enumerate(non_system_messages):
            if msg.get("role") == "user":
                last_user_idx = idx

        while (
            last_user_idx > 0
            and len(system_text) + sum(_msg_chars(m) for m in non_system_messages) > budget_chars
        ):
            non_system_messages.pop(0)
            last_user_idx -= 1
            while last_user_idx > 0 and non_system_messages[0].get("role") == "tool":
                non_system_messages.pop(0)
                last_user_idx -= 1

        # Trim oversized tool outputs (then user prompt if needed) while keeping the
        # trailing user query intact for chat templates such as Qwen3.5's Jinja template.
        overflow = (len(system_text) + sum(_msg_chars(m) for m in non_system_messages)) - budget_chars
        if overflow > 0:
            marker = "\n...[trimmed for local context]"
            tool_indices = sorted(
                (i for i, m in enumerate(non_system_messages) if m.get("role") == "tool"),
                key=lambda i: len(str(non_system_messages[i].get("content") or "")),
                reverse=True,
            )
            for ti in tool_indices:
                if overflow <= 0:
                    break
                cur = str(non_system_messages[ti].get("content") or "")
                reducible = len(cur) - 400
                if reducible <= 0:
                    continue
                cut = min(reducible, overflow + len(marker))
                keep = max(400, len(cur) - cut)
                non_system_messages[ti]["content"] = cur[:keep].rstrip() + marker
                overflow -= len(cur) - len(non_system_messages[ti]["content"])

            if overflow > 0 and last_user_idx >= 0:
                u_cur = str(non_system_messages[last_user_idx].get("content") or "")
                if len(u_cur) > 600:
                    keep = max(400, len(u_cur) - overflow - len(marker))
                    non_system_messages[last_user_idx]["content"] = u_cur[:keep].rstrip() + marker

        if not any(m.get("role") == "user" for m in non_system_messages):
            non_system_messages.insert(0, {"role": "user", "content": "Continue."})

        openai_messages: list[dict[str, Any]] = []
        if system_text:
            openai_messages.append({"role": "system", "content": system_text})
        openai_messages.extend(non_system_messages)

        payload: dict[str, Any] = {
            "model": "local-gguf",
            "messages": openai_messages,
            "temperature": temperature,
            "max_tokens": effective_max_tokens,
        }
        if disable_thinking or (not cfg.local_thinking_enabled):
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["parameters"],
                    },
                }
                for t in tools
            ]
            payload["tool_choice"] = "auto"

        async with self._local_semaphore:
            async with httpx.AsyncClient(timeout=120.0, trust_env=False) as client:
                resp = await client.post(url, json=payload)
                if resp.status_code >= 400:
                    raise RuntimeError(f"llama-server HTTP {resp.status_code}: {resp.text[:400]}")
                data = resp.json()

        choice = data["choices"][0]["message"]
        content = (choice.get("content") or "").strip()
        parsed_calls: list[ToolCallRequest] = []
        for tc in choice.get("tool_calls") or []:
            fn = tc.get("function", {})
            raw_args = fn.get("arguments", "{}")
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except Exception:
                args = {}
            parsed_calls.append(
                ToolCallRequest(
                    id=tc.get("id") or f"tc_{uuid.uuid4().hex[:8]}",
                    name=fn.get("name", ""),
                    arguments=args,
                )
            )

        if not parsed_calls and tools and content:
            valid_names = {t["name"] for t in tools}
            content, parsed_calls = _extract_json_tool_calls(content, valid_names)

        return LLMResponse(
            text=content,
            model_used=data.get("model") or "local/llama.cpp",
            provider="local",
            tool_calls=parsed_calls,
            raw_usage=data.get("usage") or {},
        )

    async def _call_gemini(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model_name: str,
        media_parts: list[dict[str, Any]],
        temperature: float,
    ) -> LLMResponse:
        key = self.cfg_mgr.get_secret("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")

        from google import genai
        from google.genai import types

        system_parts: list[str] = []
        contents: list[types.Content] = []
        idx = 0
        while idx < len(messages):
            m = messages[idx]
            role = m["role"]
            text = str(m.get("content") or "")
            if role == "system":
                system_parts.append(text)
                idx += 1
            elif role == "user":
                parts: list[types.Part] = [types.Part.from_text(text=text)]
                if idx == len(messages) - 1 and media_parts:
                    for mp in media_parts:
                        parts.append(
                            types.Part.from_bytes(data=mp["data"], mime_type=mp["mime_type"])
                        )
                contents.append(types.Content(role="user", parts=parts))
                idx += 1
            elif role == "assistant":
                parts = []
                if text:
                    parts.append(types.Part.from_text(text=text))
                for tc_idx, tc in enumerate(m.get("tool_calls") or []):
                    ts = tc.get("thought_signature")
                    if isinstance(ts, str) and ts:
                        ts = ts.encode("utf-8")
                    effective_ts = (
                        ts
                        if (isinstance(ts, bytes) and ts)
                        else (_SKIP_THOUGHT_SIGNATURE if tc_idx == 0 else None)
                    )
                    if effective_ts:
                        parts.append(
                            types.Part(
                                function_call=types.FunctionCall(
                                    name=tc["name"], args=tc.get("arguments") or {}
                                ),
                                thought_signature=effective_ts,
                            )
                        )
                    else:
                        parts.append(
                            types.Part.from_function_call(
                                name=tc["name"], args=tc.get("arguments") or {}
                            )
                        )
                if parts:
                    contents.append(types.Content(role="model", parts=parts))
                idx += 1
            elif role == "tool":
                tool_parts: list[types.Part] = []
                while idx < len(messages) and messages[idx]["role"] == "tool":
                    tm = messages[idx]
                    tool_parts.append(
                        types.Part.from_function_response(
                            name=tm.get("name", "tool"),
                            response={"result": str(tm.get("content") or "")},
                        )
                    )
                    idx += 1
                contents.append(types.Content(role="user", parts=tool_parts))
            else:
                idx += 1

        tool_decls = None
        if tools:
            decls = [
                types.FunctionDeclaration(
                    name=t["name"],
                    description=t["description"],
                    parameters_json_schema=t["parameters"],
                )
                for t in tools
            ]
            tool_decls = [types.Tool(function_declarations=decls)]

        config = types.GenerateContentConfig(
            temperature=temperature,
            system_instruction="\n\n".join(system_parts) if system_parts else None,
            tools=tool_decls,
        )

        def _invoke() -> Any:
            ca_path = certifi.where()
            for k in (
                "SSL_CERT_FILE",
                "REQUESTS_CA_BUNDLE",
                "CURL_CA_BUNDLE",
                "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH",
            ):
                cur = os.environ.get(k, "")
                if not cur or not os.path.exists(cur):
                    os.environ[k] = ca_path
            client = genai.Client(api_key=key)
            return client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            )

        resp = await asyncio.to_thread(_invoke)

        text_chunks: list[str] = []
        calls: list[ToolCallRequest] = []
        for cand in resp.candidates or []:
            if not cand.content or not cand.content.parts:
                continue
            for part in cand.content.parts:
                if getattr(part, "text", None) and getattr(part, "thought", False) is not True:
                    text_chunks.append(part.text)
                fc = getattr(part, "function_call", None)
                if fc:
                    args = dict(fc.args) if fc.args else {}
                    raw_ts = getattr(part, "thought_signature", None)
                    calls.append(
                        ToolCallRequest(
                            id=f"tc_{uuid.uuid4().hex[:8]}",
                            name=fc.name,
                            arguments=args,
                            thought_signature=raw_ts if isinstance(raw_ts, bytes) else None,
                        )
                    )

        return LLMResponse(
            text="\n".join(text_chunks).strip(),
            model_used=model_name,
            provider="gemini",
            tool_calls=calls,
        )

    async def embed(self, text: str, task: str = "document") -> list[float] | None:
        """Compute local Nomic v1.5 embedding via dedicated sidecar (port 8081), else chat llama-server."""
        raw = (text or "").strip()[:6000]
        if not raw:
            return None
        prefix = "search_query: " if str(task or "").lower() == "query" else "search_document: "
        if not raw.startswith(("search_query:", "search_document:")):
            raw = prefix + raw

        sidecar_url = os.environ.get("AUTOBOTS_EMBED_URL", "http://127.0.0.1:8081/v1/embeddings").strip()
        try:
            async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
                resp = await client.post(sidecar_url, json={"input": raw, "model": "nomic-embed-text-v1.5"})
                if resp.status_code == 200:
                    data = resp.json()
                    vec = data["data"][0]["embedding"]
                    if vec:
                        return [float(x) for x in vec]
        except Exception:
            pass

        # Fallback to chat llama-server only if dedicated sidecar unavailable
        if not await self.llama_mgr.is_healthy():
            return None
        cfg = self.cfg_mgr.config
        url = f"http://{cfg.llama_host}:{cfg.llama_port}/v1/embeddings"
        try:
            async with self._local_semaphore:
                async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
                    resp = await client.post(url, json={"input": raw, "model": "embed"})
                    if resp.status_code != 200:
                        return None
                    data = resp.json()
                    vec = data["data"][0]["embedding"]
                    return [float(x) for x in vec]
        except Exception:
            return None
