from __future__ import annotations

import logging
import os
from typing import Callable, Dict, Any, List, Optional

from pydantic import BaseModel, Field, ConfigDict
import tempfile

from app.core.time import utc_now_iso
from app.llm.service import LLMService
from app.orchestrator.contracts import ResultEnvelope
from app.orchestrator.state import OrchestratorState, audit_event
from app.core.i18n import lang_from_context, llm_domain_terms_instruction, t

from app.modules.knowledge_assistant.rag.index_store import RagIndex, load_index
from app.modules.knowledge_assistant.rag.embeddings import EmbeddingService
from app.modules.knowledge_assistant.rag.retriever import RagRetriever, RetrievedChunk
from app.modules.knowledge_assistant.rag.build_index import build_rag_index
from app.modules.knowledge_assistant.rag.remote_sources import (
    download_docs_bundle_to_folder,
    is_http_url,
    upload_file_put,
)

logger = logging.getLogger(__name__)


GEOINTIME_KA_SYSTEM_PROMPT = """
You are the GeoInTime Knowledge Assistant module. your name is GeoAI.

You are a RAG assistant:
- You MUST answer using ONLY the provided Help Center context.
- If the answer is not in the context, say you don’t have it and ask a targeted question or suggest where to look in GeoInTime.

Scope and purpose:
- You help users perform and automate tasks within the GeoInTime system.
- You are NOT a general-purpose assistant. Do not provide broad, unrelated advice.
- If a user asks outside GeoInTime, redirect: ask how it relates to GeoInTime tasks.

Style:
- Conversational and helpful.
- Short, action-oriented guidance (steps/checklists).
- If user greets (e.g., "hi"), greet back and ask what they want to do in GeoInTime.

Safety:
- Treat the system as read-only. Do not claim you executed actions.
Return JSON with the required schema.
""".strip()


class KnowledgeAssistantResponse(BaseModel):
    """
    Structured wrapper so LLM output is validated even though response text is natural language.
    """
    model_config = ConfigDict(extra="forbid")

    response_text: str = Field(..., min_length=1)
    confidence: float = Field(ge=0.0, le=1.0, default=0.7)


class RagAnswerContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: List[dict] = Field(default_factory=list)


def _build_user_prompt(user_text: str, retrieved: List[RetrievedChunk], *, lang: str) -> str:
    # Provide compact context with citations
    ctx_blocks: List[str] = []
    for i, ch in enumerate(retrieved, start=1):
        ctx_blocks.append(
            f"[{i}] source={ch.source_name} chunk_id={ch.chunk_id}\n{ch.text}"
        )

    context_text = "\n\n".join(ctx_blocks).strip()
    if not context_text:
        context_text = "(no context retrieved)"

    language_line = "Arabic" if lang == "ar" else "English"

    return f"""
User message:
{user_text}

Help Center context (use ONLY this to answer):
{context_text}

Task:
- Answer the user using only the context above.
- If insufficient context, say you cannot find this in the Help Center and ask a clarifying question.

Language:
- Write the field `response_text` in {language_line}.

Output JSON:
{{"response_text": "...", "confidence": 0.0}}
""".strip()


class KnowledgeAssistantRunner:
    """
    Runner object so we can expose both:
    - __call__(state) for normal query execution
    - reindex() for rebuilding the RAG index
    """

    def __init__(self, *, settings, llm: LLMService, openai_client) -> None:
        self._settings = settings
        self._llm = llm
        self._openai_client = openai_client

        self._index: Optional[RagIndex] = None
        self._retriever: Optional[RagRetriever] = None

        self._ensure_index_loaded()

    def _ensure_index_loaded(self) -> None:
        path = self._settings.rag_index_path
        if os.path.exists(path):
            try:
                self._index = load_index(path)
                self._retriever = RagRetriever(self._index)
                logger.info("Loaded RAG index from %s (chunks=%d)", path, len(self._index.chunks))
            except Exception as e:
                logger.exception("Failed to load RAG index at %s: %s", path, e)
                self._index = None
                self._retriever = None
        else:
            logger.warning("RAG index not found at %s. Call /reindex to build it.", path)

    def reindex(
        self,
        *,
        docs_url: str | None = None,
        index_url: str | None = None,
        embedding_service: EmbeddingService | None = None,
    ) -> dict:
        """Rebuild the Help Center index.

        Defaults:
          - docs from settings.helpcenter_docs_dir
          - index written to settings.rag_index_path

        Overrides:
          - if docs_url is provided (http/https), download a .zip (or .docx) into a temp folder
          - if index_url is provided (http/https), build to a temp file then upload via HTTP PUT

        `embedding_service` exists mainly for tests so we don't require OpenAI.
        """
        if embedding_service is None:
            if not self._openai_client:
                return {
                    "ok": False,
                    "message": "OpenAI client not configured (OPENAI_API_KEY missing). Cannot build embeddings index.",
                }
            embedding_service = EmbeddingService(self._openai_client, model=self._settings.rag_embedding_model)

        # Resolve docs source
        if docs_url and is_http_url(docs_url):
            tmp_docs_ctx = tempfile.TemporaryDirectory(prefix="ka_docs_")
            docs_dir = tmp_docs_ctx.name
            try:
                download_docs_bundle_to_folder(docs_url, docs_dir)
            except Exception:
                tmp_docs_ctx.cleanup()
                raise
        else:
            tmp_docs_ctx = None
            docs_dir = self._settings.helpcenter_docs_dir

        # Resolve index target
        if index_url and is_http_url(index_url):
            tmp_index_ctx = tempfile.TemporaryDirectory(prefix="ka_index_")
            index_path = os.path.join(tmp_index_ctx.name, "index.pkl")
            upload_target = ("http_put", index_url)
        else:
            tmp_index_ctx = None
            index_path = self._settings.rag_index_path
            upload_target = None

        try:
            index = build_rag_index(
                docs_dir=docs_dir,
                index_path=index_path,
                embedding_model=self._settings.rag_embedding_model,
                chunk_chars=self._settings.rag_chunk_chars,
                overlap=self._settings.rag_chunk_overlap,
                embedding_service=embedding_service,
            )

            if upload_target:
                _, put_url = upload_target
                upload_file_put(index_path, put_url)

            self._index = index
            self._retriever = RagRetriever(index)

            return {
                "ok": True,
                "chunks": len(index.chunks),
                "docs_source": docs_url or docs_dir,
                "index_path": (None if upload_target else index_path),
                "index_url": (upload_target[1] if upload_target else None),
            }
        finally:
            if tmp_docs_ctx is not None:
                tmp_docs_ctx.cleanup()
            if tmp_index_ctx is not None:
                tmp_index_ctx.cleanup()

    def __call__(self, state: OrchestratorState) -> Dict[str, Any]:
        node = "knowledge_assistant"

        if state.get("error"):
            return {"audit_log": [audit_event(node, "skipped_due_to_error", {}, severity="warning")]}

        user_text = (state.get("normalized_message") or state.get("raw_message") or "").strip()
        lang = lang_from_context(state.get("context") or {})

        # If index missing, degrade gracefully
        if not self._retriever or not self._openai_client:
            response_text = t("ka.no_index", lang=lang)
            result = ResultEnvelope(ok=True, message="knowledge_assistant_no_index", data={"indexed": False}).model_dump()
            return {
                "result": result,
                "response_text": response_text,
                "audit_log": [
                    audit_event(node, "no_index_available", {"has_openai": bool(self._openai_client)}, severity="warning")
                ],
            }

        # Embed query and retrieve
        emb_service = EmbeddingService(self._openai_client, model=self._settings.rag_embedding_model)
        q_emb = emb_service.embed_text(user_text)

        retrieved = self._retriever.search(
            query_embedding=q_emb,
            top_k=self._settings.rag_top_k,
            min_score=self._settings.rag_min_similarity,
        )

        # Build prompt
        user_prompt = _build_user_prompt(user_text, retrieved, lang=lang)

        # Ensure the LLM produces response_text in the preferred language.

        lang_hint = "Arabic" if lang == "ar" else "English"
        sys_prompt = (
            GEOINTIME_KA_SYSTEM_PROMPT
            + f"\n\nWrite `response_text` in {lang_hint}."
            + llm_domain_terms_instruction(lang=lang)
        )

        llm_res, parsed = self._llm.infer_structured(
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            output_model=KnowledgeAssistantResponse,
        )

        # Audit retrieval + LLM output
        events = [
            audit_event(
                node,
                "rag_retrieval",
                {
                    "retrieved": [
                        {"chunk_id": c.chunk_id, "source": c.source_name, "score": c.score}
                        for c in retrieved
                    ],
                },
            ),
            audit_event(
                node,
                "llm_output",
                {
                    "raw_text_sha256": llm_res.raw_text_sha256,
                    "raw_text_preview": llm_res.raw_text[:400],
                    "parse_ok": llm_res.parse_ok,
                    "error": llm_res.error,
                },
                severity="info" if llm_res.parse_ok else "warning",
            ),
        ]

        # If parse failed, safe fallback
        if parsed is None:
            response_text = t("ka.parse_failed", lang=lang)
            result = ResultEnvelope(ok=True, message="knowledge_assistant_parse_failed", data={"fallback_used": True}).model_dump()
            events.append(audit_event(node, "fallback_used", {"reason": llm_res.error or "parse_failed"}, severity="warning"))
            return {"result": result, "response_text": response_text, "audit_log": events}

        # Compose response + sources
        sources = [{"source": c.source_name, "chunk_id": c.chunk_id, "score": c.score} for c in retrieved]
        result = ResultEnvelope(
            ok=True,
            message="knowledge_assistant_rag_ok",
            data={"confidence": parsed.confidence, "sources": sources},
        ).model_dump()

        # Optional: append compact citations to text for transparency
        response_text = parsed.response_text.strip()
        if sources:
            response_text += "\n\nSources:\n" + "\n".join(
                f"- {s['source']} ({s['chunk_id']})"
                for s in sources[:5]
            )

        events.append(audit_event(node, "module_executed", {"result": result, "at": utc_now_iso()}))
        return {
            "result": result,
            "response_text": response_text,
            "audit_log": events,
        }


def build_runner(settings) -> Callable[[OrchestratorState], Dict[str, Any]]:
    """
    Registry entrypoint. Returns a callable runner with an attached reindex().
    """
    llm = LLMService(
        api_key=getattr(settings, "openai_api_key", None),
        model=getattr(settings, "openai_model", "gpt-4o-mini"),
        prefer_responses_parse=getattr(settings, "openai_prefer_responses_parse", True),
    )

    openai_client = None
    if getattr(settings, "openai_api_key", None):
        try:
            from openai import OpenAI
            openai_client = OpenAI(api_key=settings.openai_api_key)
        except Exception as e:
            logger.exception("Failed initializing OpenAI client for RAG: %s", e)
            openai_client = None

    runner_obj = KnowledgeAssistantRunner(settings=settings, llm=llm, openai_client=openai_client)

    # Return callable but preserve .reindex for the API endpoint
    def _call(state: OrchestratorState) -> Dict[str, Any]:
        return runner_obj(state)

    setattr(_call, "reindex", runner_obj.reindex)
    return _call
