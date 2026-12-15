"""OpenAI-compatible LM Studio client and provider-independent AI router."""

from __future__ import annotations

import logging
import re
from typing import Any, Sequence

import httpx

from research_pipeline.rag.gemini_client import GeminiClient

logger = logging.getLogger(__name__)

_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _strip_thinking(text: str) -> str:
    return _THINK_TAG_RE.sub("", text or "").strip()


def _approx_tokens(text: str) -> int:
    return max(1, (len(text or "") + 3) // 4)


_HEAVY_TASK_INTENTS = {
    "pdf_summary",
    "question_generation",
    "document_comparison",
    "excerpt_explanation",
    "section_question",
}


class LMStudioClient:
    """Talks to a local OpenAI-compatible LM Studio server (`/v1/chat/completions`)."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:1234/v1",
        api_key: str = "lm-studio",
        model: str = "qwen3.5-4b",
        timeout: float = 120.0,
        max_tokens: int = 1800,
        disable_thinking: bool = True,
    ) -> None:
        self.base_url = (base_url or "http://127.0.0.1:1234/v1").rstrip("/")
        self.api_key = (api_key or "lm-studio").strip()
        self.model = (model or "qwen3.5-4b").strip()
        self.timeout = timeout
        self.default_max_tokens = max_tokens
        self.disable_thinking = disable_thinking

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def list_models(self, timeout: float = 4.0) -> list[str]:
        """List model IDs advertised by the LM Studio `/v1/models` endpoint."""
        resp = httpx.get(
            f"{self.base_url}/models",
            headers=self._headers(),
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        return [
            str(item["id"])
            for item in payload.get("data", [])
            if isinstance(item, dict) and item.get("id")
        ]

    def _detect_loaded_model_info(self, timeout: float = 3.0) -> dict[str, Any] | None:
        """Query LM Studio `/api/v0/models` for loaded model ID and context length."""
        root = self.base_url.removesuffix("/v1")
        try:
            resp = httpx.get(f"{root}/api/v0/models", headers=self._headers(), timeout=timeout)
            if resp.status_code != 200:
                return None
            items = resp.json().get("data") or []
            for item in items:
                if (
                    isinstance(item, dict)
                    and item.get("state") == "loaded"
                    and item.get("type") in (None, "llm", "vlm")
                    and item.get("id")
                ):
                    return item
        except Exception:
            return None
        return None

    def _detect_loaded_model(self, timeout: float = 3.0) -> str | None:
        """Query LM Studio's `/api/v0/models` to find an already-loaded LLM when available."""
        info = self._detect_loaded_model_info(timeout=timeout)
        return str(info["id"]) if info and info.get("id") else None

    def get_context_length(self) -> int:
        """Return active LM Studio context window length (defaults safely to 8192)."""
        info = self._detect_loaded_model_info(timeout=2.0)
        if info:
            ctx = info.get("loaded_context_length") or info.get("max_context_length")
            if isinstance(ctx, int) and ctx >= 2048:
                return ctx
        return 8192

    def get_safe_input_budget(self) -> int:
        """Maximum input prompt+history tokens safe for local Qwen without context overflow."""
        ctx = self.get_context_length()
        return max(2400, ctx - max(int(self.default_max_tokens), 1200) - 400)

    def resolve_active_model(self) -> str:
        """Pick configured model if available, otherwise fall back to an active LM Studio chat model."""
        try:
            models = self.list_models(timeout=3.0)
        except Exception:
            return self.model
        if self.model in models:
            return self.model
        loaded = self._detect_loaded_model(timeout=2.5)
        if loaded:
            return loaded
        chat_candidates = [m for m in models if "embed" not in m.lower()]
        return chat_candidates[0] if chat_candidates else self.model

    def health_check(self) -> dict[str, Any]:
        """Inspect LM Studio reachability without raising."""
        try:
            models = self.list_models(timeout=3.0)
            chat_models = [m for m in models if "embed" not in m.lower()]
            loaded_info = self._detect_loaded_model_info(timeout=2.0)
            loaded = str(loaded_info["id"]) if loaded_info and loaded_info.get("id") else None
            loaded_ctx = (
                loaded_info.get("loaded_context_length")
                if isinstance(loaded_info, dict)
                else None
            )
            active = (
                self.model
                if self.model in chat_models
                else (loaded or (chat_models[0] if chat_models else self.model))
            )
            return {
                "reachable": True,
                "provider": "lm_studio",
                "base_url": self.base_url,
                "active_model": active,
                "configured_model": self.model,
                "loaded_model": loaded,
                "loaded_context_length": loaded_ctx or 8192,
                "available_models_count": len(models),
                "chat_models": chat_models,
            }
        except Exception as exc:
            return {
                "reachable": False,
                "provider": "lm_studio",
                "base_url": self.base_url,
                "active_model": self.model,
                "configured_model": self.model,
                "error": str(exc),
            }

    @staticmethod
    def _extract_choice_text(data: dict[str, Any]) -> str:
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("LM Studio returned no completion choices.")
        msg = choices[0].get("message") or {}
        content = _strip_thinking(str(msg.get("content") or ""))
        if content:
            return content
        # Handle models that placed the final output inside reasoning_content due to small max_tokens
        reasoning = str(msg.get("reasoning_content") or "").strip()
        if reasoning:
            raise RuntimeError(
                "LM Studio model exhausted token budget inside reasoning before writing an answer; "
                "increase LM_STUDIO_MAX_TOKENS or disable model thinking."
            )
        raise RuntimeError("LM Studio returned an empty assistant message.")

    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        system_prompt: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> tuple[str, str]:
        """Call `/v1/chat/completions` with full conversation messages and return `(text, model_id)`."""
        model_id = self.resolve_active_model()
        prepared: list[dict[str, str]] = []
        sys_parts: list[str] = []
        if system_prompt and system_prompt.strip():
            sys_parts.append(system_prompt.strip())
        if self.disable_thinking:
            sys_parts.append("/no_think")
        if sys_parts:
            prepared.append({"role": "system", "content": "\n\n".join(sys_parts)})

        for m in messages:
            role = str(m.get("role") or "user")
            content = str(m.get("content") or "").strip()
            if content and role in {"user", "assistant", "system"}:
                prepared.append({"role": role, "content": content})

        if not any(m["role"] == "user" for m in prepared):
            raise ValueError("At least one user message is required.")

        token_limit = max(int(max_tokens or self.default_max_tokens), 1200)
        # Fit system prompt + recent conversation turns safely within loaded LM Studio context length
        safe_budget = max(2400, self.get_context_length() - token_limit - 300)
        if len(prepared) > 2:
            # Always preserve system prompt (if present) and the current (last) user turn
            head = [prepared[0]] if prepared[0]["role"] == "system" else []
            middle = prepared[len(head) : -1]
            tail = [prepared[-1]]
            total_tok = sum(_approx_tokens(m["content"]) + 8 for m in head + middle + tail)
            while middle and total_tok > safe_budget:
                removed = middle.pop(0)
                total_tok -= _approx_tokens(removed["content"]) + 8
            prepared = head + middle + tail

        payload: dict[str, Any] = {
            "model": model_id,
            "messages": prepared,
            "temperature": temperature,
            "max_tokens": token_limit,
        }
        if self.disable_thinking:
            # LM Studio + llama.cpp (Qwen 3 / 3.5) disable hidden reasoning tokens via reasoning_effort="none".
            payload["reasoning_effort"] = "none"

        def _post(req_payload: dict[str, Any]) -> httpx.Response:
            return httpx.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json=req_payload,
                timeout=self.timeout,
            )

        try:
            resp = _post(payload)
            if resp.status_code == 400 and "reasoning_effort" in payload:
                fallback_payload = dict(payload)
                fallback_payload.pop("reasoning_effort", None)
                resp = _post(fallback_payload)
        except httpx.HTTPError as exc:
            raise RuntimeError(f"LM Studio at {self.base_url} is unreachable: {exc}") from exc

        if resp.status_code != 200:
            raise RuntimeError(f"LM Studio error HTTP {resp.status_code}: {resp.text[:300]}")

        text = self._extract_choice_text(resp.json())
        return text, str(resp.json().get("model") or model_id)

    def generate_answer(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> tuple[str, str]:
        """Single-turn compatible interface matching `GeminiClient.generate_answer`."""
        return self.chat(
            [{"role": "user", "content": user_prompt}],
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )


class AIProviderRouter:
    """Capability- & context-aware dual-AI router coordinating Qwen 3.5 (LM Studio) and Gemini API."""

    def __init__(
        self,
        *,
        provider: str = "auto",
        lm_studio: LMStudioClient | None = None,
        gemini: GeminiClient | None = None,
        fallback_to_gemini: bool = True,
    ) -> None:
        self.provider = (provider or "auto").strip().lower()
        self.lm_studio = lm_studio or LMStudioClient()
        self.gemini = gemini or GeminiClient()
        self.fallback_to_gemini = fallback_to_gemini
        self.last_provider_used: str = self.provider
        self.last_routing_reason: str = ""

    def select_preferred_provider(
        self,
        *,
        task_intent: str | None = None,
        estimated_tokens: int = 0,
        full_document: bool = False,
        provider_override: str | None = None,
    ) -> str:
        """Resolve which provider ('gemini' or 'lm_studio') should execute a given request."""
        selected = (provider_override or self.provider or "auto").strip().lower()
        if selected == "gemini":
            return "gemini"
        if selected == "lm_studio":
            return "lm_studio"

        # Smart Hybrid ('auto'): use Gemini API for complex synthesis / long-context tasks
        # and local Qwen 3.5 for lightweight fast Q&A within Qwen's safe context window.
        has_gemini = bool(self.gemini.api_key)
        lm_budget = 5200
        if self.lm_studio.health_check().get("reachable"):
            lm_budget = self.lm_studio.get_safe_input_budget()
        else:
            return "gemini" if has_gemini else "lm_studio"

        needs_deep_or_long = (
            full_document
            or (task_intent or "") in _HEAVY_TASK_INTENTS
            or estimated_tokens > lm_budget
        )
        if has_gemini and needs_deep_or_long:
            return "gemini"
        return "lm_studio"

    def context_budget_for_request(
        self,
        *,
        task_intent: str | None = None,
        estimated_tokens: int = 0,
        full_document: bool = False,
        provider_override: str | None = None,
        configured_full_budget: int = 120000,
    ) -> int:
        """Return safe single-pass token budget matching the provider that will execute."""
        target = self.select_preferred_provider(
            task_intent=task_intent,
            estimated_tokens=estimated_tokens,
            full_document=full_document,
            provider_override=provider_override,
        )
        if target == "gemini" and self.gemini.api_key:
            return max(16000, int(configured_full_budget))
        if hasattr(self.lm_studio, "get_safe_input_budget"):
            return self.lm_studio.get_safe_input_budget()
        return 4200

    def _ordered_backends(
        self,
        override: str | None = None,
        *,
        task_intent: str | None = None,
        estimated_tokens: int = 0,
        full_document: bool = False,
    ) -> list[tuple[str, Any]]:
        selected = (override or self.provider or "auto").strip().lower()
        if selected == "gemini":
            if self.lm_studio.health_check().get("reachable"):
                return [("gemini", self.gemini), ("lm_studio", self.lm_studio)]
            return [("gemini", self.gemini)]

        if selected == "auto":
            preferred = self.select_preferred_provider(
                task_intent=task_intent,
                estimated_tokens=estimated_tokens,
                full_document=full_document,
                provider_override="auto",
            )
            backends: list[tuple[str, Any]] = []
            if preferred == "gemini":
                if self.gemini.api_key:
                    backends.append(("gemini", self.gemini))
                backends.append(("lm_studio", self.lm_studio))
            else:
                backends.append(("lm_studio", self.lm_studio))
                if self.fallback_to_gemini and self.gemini.api_key:
                    backends.append(("gemini", self.gemini))
            return backends

        # Explicit "lm_studio": primary LM Studio, optional Gemini fallback if local unavailable/fails
        backends = [("lm_studio", self.lm_studio)]
        if self.fallback_to_gemini and self.gemini.api_key:
            backends.append(("gemini", self.gemini))
        return backends

    def health_check(self) -> dict[str, Any]:
        """Report combined health for primary and backup AI providers."""
        lm_status = self.lm_studio.health_check()
        gem_status = self.gemini.health_check()
        if self.provider == "gemini":
            primary = dict(gem_status)
        elif self.provider == "auto":
            if lm_status.get("reachable") and gem_status.get("reachable"):
                primary = dict(lm_status)
                primary["active_model"] = f"{lm_status.get('active_model')} + {gem_status.get('active_model')}"
            elif gem_status.get("reachable"):
                primary = dict(gem_status)
            else:
                primary = dict(lm_status)
        else:
            primary = dict(lm_status)
            if not primary.get("reachable") and self.fallback_to_gemini and gem_status.get("reachable"):
                primary = dict(gem_status)
                primary["fallback_active"] = True
        primary["configured_provider"] = self.provider
        primary["providers"] = {
            "lm_studio": lm_status,
            "gemini": gem_status,
        }
        return primary

    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        system_prompt: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        provider_override: str | None = None,
        task_intent: str | None = None,
        full_document: bool = False,
    ) -> tuple[str, str]:
        """Generate an assistant response using capability-aware routing with safe fallback."""
        est_tokens = _approx_tokens(system_prompt or "") + sum(
            _approx_tokens(str(m.get("content") or "")) for m in messages
        )
        errors: list[str] = []
        for prov_name, client in self._ordered_backends(
            provider_override,
            task_intent=task_intent,
            estimated_tokens=est_tokens,
            full_document=full_document,
        ):
            try:
                if hasattr(client, "chat"):
                    text, model_id = client.chat(
                        messages,
                        system_prompt=system_prompt,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                else:
                    user_text = "\n\n".join(
                        f"{m.get('role', 'user').title()}: {m.get('content', '')}"
                        for m in messages
                    )
                    text, model_id = client.generate_answer(
                        system_prompt or "",
                        user_text,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                self.last_provider_used = prov_name
                self.last_routing_reason = (
                    f"{prov_name} ({provider_override or self.provider}, ~{est_tokens} prompt tok)"
                )
                return text, model_id
            except Exception as exc:
                logger.warning("AI provider %s failed: %s", prov_name, exc)
                errors.append(f"{prov_name}: {exc}")

        raise RuntimeError(
            "No configured AI provider could generate a response. " + " | ".join(errors)
        )

    def generate_answer(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> tuple[str, str]:
        """Single-turn convenience wrapper used by existing RAG pipeline callers."""
        return self.chat(
            [{"role": "user", "content": user_prompt}],
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )
