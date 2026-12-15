"""Google Gemini Generative Language API client for grounded Pipeline B answers."""

from __future__ import annotations

import time
from typing import Any

import httpx

DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_MODEL = "gemini-3-flash-preview"
DEFAULT_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-flash-latest",
)
_RETRYABLE_STATUS_CODES = {404, 429, 500, 502, 503, 504}


class GeminiClient:
    """Talks to Google AI Studio Generative Language REST API using `x-goog-api-key`."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = DEFAULT_GEMINI_MODEL,
        base_url: str = DEFAULT_GEMINI_BASE_URL,
        timeout: float = 120.0,
        fallback_models: list[str] | tuple[str, ...] | None = None,
        thinking_budget: int | None = 0,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = self._normalize_model_name(model or DEFAULT_GEMINI_MODEL)
        self.base_url = (base_url or DEFAULT_GEMINI_BASE_URL).rstrip("/")
        self.timeout = timeout
        if fallback_models is None:
            candidates = DEFAULT_FALLBACK_MODELS
        else:
            candidates = tuple(fallback_models)
        seen: set[str] = {self.model}
        deduped_fallbacks: list[str] = []
        for candidate in candidates:
            normalized = self._normalize_model_name(candidate)
            if normalized and normalized not in seen:
                seen.add(normalized)
                deduped_fallbacks.append(normalized)
        self.fallback_models = tuple(deduped_fallbacks)
        self.thinking_budget = thinking_budget

    @staticmethod
    def _normalize_model_name(model: str) -> str:
        clean = model.strip()
        return clean.removeprefix("models/")

    def _headers(self) -> dict[str, str]:
        return {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }

    def list_models(self, timeout: float = 8.0) -> list[str]:
        """Fetch Gemini model IDs that support `generateContent` for this API key."""
        if not self.api_key:
            return []
        resp = httpx.get(
            f"{self.base_url}/models",
            params={"pageSize": 100},
            headers=self._headers(),
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        models: list[str] = []
        for item in payload.get("models", []):
            methods = item.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            name = item.get("name", "")
            if name:
                models.append(self._normalize_model_name(name))
        return models

    def health_check(self) -> dict[str, Any]:
        """Return Gemini API connectivity and active model status without raising."""
        if not self.api_key:
            return {
                "reachable": False,
                "provider": "gemini",
                "base_url": self.base_url,
                "active_model": self.model,
                "configured_model": self.model,
                "error": "GEMINI_API_KEY is not set in .env.",
            }
        try:
            models = self.list_models(timeout=5.0)
            return {
                "reachable": True,
                "provider": "gemini",
                "base_url": self.base_url,
                "available_models_count": len(models),
                "active_model": self.model,
                "configured_model": self.model,
                "fallback_models": list(self.fallback_models),
            }
        except Exception as exc:
            return {
                "reachable": False,
                "provider": "gemini",
                "base_url": self.base_url,
                "active_model": self.model,
                "configured_model": self.model,
                "error": str(exc),
            }

    @staticmethod
    def _extract_error_message(resp: httpx.Response) -> str:
        try:
            body = resp.json()
        except Exception:
            return f"HTTP {resp.status_code}: {resp.text[:300]}"
        err = body.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or resp.text[:300]
            return f"HTTP {resp.status_code}: {msg}"
        return f"HTTP {resp.status_code}: {resp.text[:300]}"

    @staticmethod
    def _extract_text(data: dict[str, Any]) -> str:
        candidates = data.get("candidates") or []
        if not candidates:
            feedback = data.get("promptFeedback") or {}
            block_reason = feedback.get("blockReason")
            if block_reason:
                raise RuntimeError(f"Gemini blocked the prompt ({block_reason}).")
            raise RuntimeError("Gemini API returned no candidate responses.")

        candidate = candidates[0]
        parts = (candidate.get("content") or {}).get("parts") or []
        text_chunks = [
            part.get("text", "")
            for part in parts
            if isinstance(part, dict) and part.get("text") and not part.get("thought")
        ]
        answer = "".join(text_chunks).strip()
        if answer:
            return answer

        finish_reason = candidate.get("finishReason")
        if finish_reason and finish_reason != "STOP":
            raise RuntimeError(f"Gemini returned empty text (finishReason={finish_reason}).")
        raise RuntimeError("Gemini API returned an empty response.")

    def _build_payload(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float,
        max_tokens: int | None,
        include_thinking_config: bool,
        contents: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        generation_config: dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": int(max_tokens) if max_tokens is not None else 4096,
        }
        if include_thinking_config and self.thinking_budget is not None:
            generation_config["thinkingConfig"] = {"thinkingBudget": self.thinking_budget}

        payload: dict[str, Any] = {
            "contents": contents or [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": generation_config,
        }
        if system_prompt and system_prompt.strip():
            payload["system_instruction"] = {"parts": [{"text": system_prompt}]}
        return payload

    def chat(
        self,
        messages: list[dict[str, str]] | tuple[dict[str, str], ...],
        *,
        system_prompt: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> tuple[str, str]:
        """Multi-turn conversation interface over Gemini `contents`."""
        contents: list[dict[str, Any]] = []
        for msg in messages:
            role = "model" if msg.get("role") == "assistant" else "user"
            txt = str(msg.get("content") or "").strip()
            if txt:
                contents.append({"role": role, "parts": [{"text": txt}]})
        if not contents:
            raise ValueError("At least one user message is required.")
        return self._execute_generate(
            system_prompt or "",
            "",
            temperature=temperature,
            max_tokens=max_tokens,
            contents=contents,
        )

    def generate_answer(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> tuple[str, str]:
        """Call Gemini `:generateContent` and return `(answer_text, model_id)`."""
        return self._execute_generate(
            system_prompt,
            user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            contents=None,
        )

    def _execute_generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float,
        max_tokens: int | None,
        contents: list[dict[str, Any]] | None,
    ) -> tuple[str, str]:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured. Add it to .env and restart the API.")

        candidate_models = [self.model, *self.fallback_models]
        last_error = "Unknown Gemini API error"

        for idx, model_id in enumerate(candidate_models):
            url = f"{self.base_url}/models/{model_id}:generateContent"
            use_thinking = self.thinking_budget is not None

            for attempt in range(2):
                payload = self._build_payload(
                    system_prompt,
                    user_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    include_thinking_config=use_thinking,
                    contents=contents,
                )
                try:
                    resp = httpx.post(
                        url,
                        headers=self._headers(),
                        json=payload,
                        timeout=self.timeout,
                    )
                except httpx.HTTPError as exc:
                    last_error = f"{model_id}: {exc}"
                    if attempt == 0:
                        time.sleep(0.4)
                        continue
                    break

                if resp.status_code == 200:
                    text = self._extract_text(resp.json())
                    return text, model_id

                # Some Lite/alias models reject `thinkingConfig`; retry once without it.
                if resp.status_code == 400 and use_thinking:
                    use_thinking = False
                    continue

                err_msg = self._extract_error_message(resp)
                last_error = f"{model_id} -> {err_msg}"

                if resp.status_code in _RETRYABLE_STATUS_CODES:
                    if resp.status_code == 503 and attempt == 0 and idx == 0:
                        time.sleep(0.5)
                        continue
                    break

                # Non-retryable client error (e.g., invalid key 401/403 or bad payload 400).
                raise RuntimeError(f"Gemini API rejected the request ({last_error}).")

        raise RuntimeError(f"Gemini API failed across candidate models ({last_error}).")
