"""Pipeline B: Intent-routed RAG, LM Studio / Gemini clients, context builder & citations."""

from research_pipeline.rag.context import (
    GENERAL_SYSTEM_PROMPT,
    GREETING_RESPONSE,
    SYSTEM_PROMPT,
    build_context_prompt,
    verify_and_clean_citations,
)
from research_pipeline.rag.gemini_client import GeminiClient
from research_pipeline.rag.intent import IntentDecision, detect_intent
from research_pipeline.rag.lm_studio import AIProviderRouter, LMStudioClient
from research_pipeline.rag.qa_pipeline import ResearchQAPipeline

__all__ = [
    "AIProviderRouter",
    "GeminiClient",
    "LMStudioClient",
    "ResearchQAPipeline",
    "GENERAL_SYSTEM_PROMPT",
    "GREETING_RESPONSE",
    "SYSTEM_PROMPT",
    "IntentDecision",
    "build_context_prompt",
    "detect_intent",
    "verify_and_clean_citations",
]
