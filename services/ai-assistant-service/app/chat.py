"""AI Assistant orchestration: guardrails -> routing -> RAG or tool-calling -> output checks -> audit."""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from app.audit import AuditLog
from app.common import ApiError, CurrentUser, correlation_id_var, log_event
from app.config import Settings
from app.guardrails import REFUSAL_MESSAGES, check_input, mask_output
from app.llm import ContentFilteredError, LLMClient, LLMError, Usage
from app.prompts import PromptRegistry
from app.rag import RagService, RetrievedChunk
from app.ratelimit import RateLimiter
from app.schemas import parse_rag_answer
from app.tools import TOOLS, ToolExecutor


@dataclass
class Overrides:
    """Experiment-only overrides (ADMIN). Production requests always use the committed configuration."""
    prompt_version: Optional[str] = None
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    max_tokens: Optional[int] = None
    top_k: Optional[int] = None
    threshold: Optional[float] = None
    collection: Optional[str] = None
    use_rag: bool = True
    experiment: bool = False


@dataclass
class Outcome:
    type: str
    answer: str
    sources: list[dict] = field(default_factory=list)
    confidence: Optional[float] = None
    template: Optional[str] = None
    version: Optional[str] = None
    params: dict = field(default_factory=dict)
    escalation_reason: Optional[str] = None
    tool_calls: list[dict] = field(default_factory=list)
    debug: dict = field(default_factory=dict)
    error_code: Optional[str] = None


class Assistant:
    def __init__(self, settings: Settings, llm: LLMClient, rag: RagService, prompts: PromptRegistry, audit: AuditLog):
        self.s = settings
        self.llm = llm
        self.rag = rag
        self.prompts = prompts
        self.audit = audit
        self.limiter = RateLimiter(settings.rate_limit_per_minute)

    # ================================================================== entry point
    def handle(self, user: CurrentUser, message: str, endpoint: str, *, account_id: Optional[str] = None,
               force_intent: Optional[str] = None, limit: int = 5, overrides: Optional[Overrides] = None) -> dict:
        ov = overrides or Overrides()
        start = time.perf_counter()
        usage = Usage()
        ref = correlation_id_var.get()[:8]
        base_audit = {"user_id": user.user_id, "role": user.role, "correlation_id": correlation_id_var.get(),
                      "endpoint": endpoint, "model_deployment": self.s.chat_deployment,
                      "embedding_deployment": self.s.embedding_deployment, "experiment": ov.experiment}

        # ---- governance: per-user rate limit (experiments are exempt so E1-E5 can run)
        if not ov.experiment:
            wait = self.limiter.check(user.user_id)
            if wait:
                self.audit.write({**base_audit, "guardrail_outcome": "rate_limited", "response_type": "error",
                                  "error_code": "AI_RATE_LIMITED", "latency_ms": 0})
                log_event("ai_rate_limited", logging.WARNING, user_id=user.user_id)
                raise ApiError(429, "AI_RATE_LIMITED", f"AI assistant limit is {self.s.rate_limit_per_minute} requests per minute",
                               headers={"Retry-After": str(wait)})

        # ---- LLM fundamentals: maximum input size (reject, with the limit stated)
        text = message.strip()
        if len(text) > self.s.max_input_chars:
            self.audit.write({**base_audit, "guardrail_outcome": "input_too_long", "response_type": "error",
                              "error_code": "INPUT_TOO_LONG", "masked_question": f"<{len(text)} chars, not stored>"})
            raise ApiError(413, "INPUT_TOO_LONG", f"Your message is {len(text)} characters; the maximum is "
                                                  f"{self.s.max_input_chars} characters. Please shorten it.")

        # ---- input guardrails
        chk = check_input(text)
        if chk.pii_types:
            log_event("pii_masked", types=chk.pii_types)
        if not chk.allowed:
            if chk.outcome == "blocked_injection":
                log_event("prompt_injection_blocked", logging.WARNING, user_id=user.user_id,
                          patterns=chk.injection_hits, masked_question=chk.masked_text[:300])
            outcome = Outcome(type="escalation" if chk.outcome == "escalation" else
                              ("blocked" if chk.outcome == "blocked_injection" else "refusal"),
                              answer=REFUSAL_MESSAGES[chk.outcome].format(ref=ref),
                              escalation_reason="user_requested_human" if chk.outcome == "escalation" else None)
            return self._finish(outcome, chk, usage, base_audit, start)

        intent = force_intent or chk.intent
        try:
            if intent == "transaction_explanation":
                outcome = self._explain_transactions(user, chk.masked_text, account_id, limit, usage)
            elif not ov.use_rag:
                outcome = self._model_only(chk.masked_text, usage, ov)
            else:
                outcome = self._rag_answer(chk.masked_text, usage, ov)
        except ContentFilteredError as exc:
            outcome = Outcome(type="content_filtered", answer=REFUSAL_MESSAGES["content_filtered"], error_code=exc.code)
            chk.outcome = f"content_filtered_{exc.where}"
        except LLMError as exc:
            self._finish(Outcome(type="error", answer="", error_code=exc.code), chk, usage, base_audit, start)
            raise ApiError(exc.status, exc.code, exc.message)
        return self._finish(outcome, chk, usage, base_audit, start)

    # ================================================================== RAG Q&A
    def _rag_answer(self, question: str, usage: Usage, ov: Overrides) -> Outcome:
        version = ov.prompt_version or self.s.prompt_version_rag
        tmpl = self.prompts.get("rag_answer", version)
        params = {"temperature": self.s.temperature if ov.temperature is None else ov.temperature,
                  "top_p": ov.top_p or self.s.top_p, "max_tokens": ov.max_tokens or self.s.max_output_tokens,
                  "top_k": ov.top_k or self.s.top_k,
                  "threshold": self.s.similarity_threshold if ov.threshold is None else ov.threshold,
                  "collection": ov.collection or self.s.collection}
        hits, passing, emb_tokens = self.rag.retrieve(question, params["top_k"], params["threshold"], params["collection"])
        usage.embedding_tokens += emb_tokens
        debug = {"retrieved": [{**h.citation(), "passed_threshold": h in passing} for h in hits]}

        # Grounding rule: nothing above the similarity threshold -> safe answer, the chat model is NOT called.
        if not passing:
            log_event("rag_not_found", top_score=round(hits[0].score, 3) if hits else None, threshold=params["threshold"])
            return Outcome(type="not_found", answer=REFUSAL_MESSAGES["not_found"], template="rag_answer", version=version,
                           params=params, confidence=0.0, debug=debug)

        context = "\n\n".join(f"[{h.sid}] (document: {h.document}, page {h.page})\n{h.text}" for h in passing)
        debug["context"] = context
        messages = tmpl.render(context=context, question=question)
        res = self.llm.chat(messages, temperature=params["temperature"], top_p=params["top_p"], max_tokens=params["max_tokens"],
                            purpose="rag_answer", prompt_version=f"rag_answer/{version}",
                            response_format={"type": "json_object"} if tmpl.json_output else None)
        usage.add_chat(res.usage)
        raw = res.message.content or ""
        debug["raw_model_output"] = raw

        if not tmpl.json_output:  # v0 plain prompt - baseline for experiment E1 only
            debug["format_valid"] = False
            return Outcome(type="rag_answer", answer=raw.strip(), sources=[h.citation() for h in passing],
                           confidence=None, template="rag_answer", version=version, params=params, debug=debug)

        parsed = parse_rag_answer(raw)
        if parsed is None:  # structured-output validation failed -> one repair attempt at temperature 0
            log_event("json_validation_failed", logging.WARNING, prompt_version=version, preview=raw[:120])
            repair = messages + [{"role": "assistant", "content": raw},
                                 {"role": "user", "content": "Your reply was not valid JSON for the required schema. Reply again with ONLY the JSON object "
                                                             "with keys answer, sources, confidence, answer_found."}]
            res2 = self.llm.chat(repair, temperature=0.0, top_p=1.0, max_tokens=params["max_tokens"], purpose="rag_answer_repair",
                                 prompt_version=f"rag_answer/{version}", response_format={"type": "json_object"})
            usage.add_chat(res2.usage)
            parsed = parse_rag_answer(res2.message.content or "")
        debug["format_valid"] = parsed is not None
        if parsed is None:
            return Outcome(type="escalation", answer=REFUSAL_MESSAGES["low_confidence"], template="rag_answer", version=version,
                           params=params, confidence=0.0, escalation_reason="invalid_model_output", debug=debug)

        by_id = {h.sid: h for h in passing}
        cited = [by_id[s] for s in parsed.sources if s in by_id]   # citations are mapped server-side: no invented sources
        if not parsed.answer_found or not cited:
            # Output grounding guardrail: no source -> no answer.
            log_event("grounding_enforced", answer_found=parsed.answer_found, cited=len(cited))
            return Outcome(type="not_found", answer=REFUSAL_MESSAGES["not_found"], template="rag_answer", version=version,
                           params=params, confidence=parsed.confidence, debug=debug)
        return Outcome(type="rag_answer", answer=parsed.answer, sources=[c.citation() for c in cited],
                       confidence=parsed.confidence, template="rag_answer", version=version, params=params, debug=debug,
                       escalation_reason="low_confidence" if parsed.confidence < self.s.low_confidence_threshold else None)

    # ================================================================== model only (experiment E5)
    def _model_only(self, question: str, usage: Usage, ov: Overrides) -> Outcome:
        tmpl = self.prompts.get("model_only", "v1")
        params = {"temperature": self.s.temperature if ov.temperature is None else ov.temperature,
                  "top_p": ov.top_p or self.s.top_p, "max_tokens": ov.max_tokens or self.s.max_output_tokens}
        res = self.llm.chat(tmpl.render(question=question), purpose="model_only", prompt_version="model_only/v1",
                            temperature=params["temperature"], top_p=params["top_p"], max_tokens=params["max_tokens"])
        usage.add_chat(res.usage)
        return Outcome(type="model_only", answer=(res.message.content or "").strip(), template="model_only", version="v1", params=params)

    # ================================================================== transactions (function calling)
    def _explain_transactions(self, user: CurrentUser, question: str, account_id: Optional[str], limit: int, usage: Usage) -> Outcome:
        version = self.s.prompt_version_tx
        tmpl = self.prompts.get("transaction_explain", version)
        params = {"temperature": self.s.tx_temperature, "top_p": self.s.top_p, "max_tokens": self.s.tx_max_output_tokens}
        executor = ToolExecutor(self.s, user)
        messages: list[dict[str, Any]] = tmpl.render(question=question, account_hint=account_id or "not specified", limit=limit)
        answer = None
        for step in range(5):
            choice = "required" if step == 0 else "auto"
            try:
                res = self.llm.chat(messages, tools=TOOLS, tool_choice=choice, purpose="transaction_explain",
                                    prompt_version=f"transaction_explain/{version}", **params)
            except LLMError as exc:
                # Some providers (e.g. Groq) return 400 "tool_use_failed" when tool use is required but the model
                # decides no tool fits the question: retry once with tool use optional instead of failing.
                if choice != "required" or "tool_use_failed" not in exc.message:
                    raise
                log_event("tool_choice_relaxed", logging.WARNING, purpose="transaction_explain")
                res = self.llm.chat(messages, tools=TOOLS, tool_choice="auto", purpose="transaction_explain",
                                    prompt_version=f"transaction_explain/{version}", **params)
            usage.add_chat(res.usage)
            msg = res.message
            if msg.tool_calls:
                messages.append({"role": "assistant", "content": msg.content,
                                 "tool_calls": [{"id": tc.id, "type": "function",
                                                 "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                                                for tc in msg.tool_calls]})
                for tc in msg.tool_calls:
                    result = executor.execute(tc.function.name, tc.function.arguments)
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result, default=str)})
                continue
            answer = (msg.content or "").strip()
            break
        if not answer:
            answer = "I couldn't retrieve your transactions just now. Please try again or view your statement in the app."
        return Outcome(type="transaction_explanation", answer=answer, template="transaction_explain", version=version,
                       params=params, tool_calls=executor.trace, confidence=None)

    # ================================================================== experiment helper (E5 judge)
    def judge(self, question: str, answer: str, context: str) -> dict:
        tmpl = self.prompts.get("eval_judge", "v1")
        res = self.llm.chat(tmpl.render(question=question, answer=answer, context=context or "(no context provided)"),
                            temperature=0.0, top_p=1.0, max_tokens=600, purpose="eval_judge", prompt_version="eval_judge/v1",
                            response_format={"type": "json_object"})
        try:
            data = json.loads(res.message.content or "{}")
        except ValueError:
            data = {"error": "judge returned invalid JSON"}
        data["usage"] = {"prompt_tokens": res.usage.prompt_tokens, "completion_tokens": res.usage.completion_tokens}
        return data

    # ================================================================== output guardrails + audit
    def _finish(self, out: Outcome, chk, usage: Usage, base_audit: dict, start: float) -> dict:
        answer, leaked = mask_output(out.answer)
        if leaked:
            log_event("output_pii_masked", logging.WARNING, types=leaked)
        ref = correlation_id_var.get()[:8]
        escalation = {"required": bool(out.escalation_reason), "reason": out.escalation_reason,
                      "message": REFUSAL_MESSAGES["low_confidence"].format(ref=ref) if out.escalation_reason == "low_confidence"
                      else (f"Escalated to a human colleague (reference {ref})." if out.escalation_reason else None),
                      "reference": ref if out.escalation_reason else None}
        if out.escalation_reason:
            log_event("human_escalation", logging.WARNING, reason=out.escalation_reason, reference=ref, user_id=base_audit["user_id"])
        latency = round((time.perf_counter() - start) * 1000, 1)
        guardrail_outcome = chk.outcome if chk.outcome != "passed" else ("grounded" if out.type == "rag_answer" else
                                                                         ("not_found" if out.type == "not_found" else "passed"))
        response = {
            "type": out.type,
            "answer": answer,
            "sources": out.sources,
            "confidence": out.confidence,
            "escalation": escalation,
            "tool_calls": out.tool_calls,
            "guardrails": {"outcome": guardrail_outcome, "input_pii_masked": bool(chk.pii_types), "pii_types": chk.pii_types,
                           "masked_question": chk.masked_text, "output_pii_masked": leaked, "checks": chk.checks},
            "usage": usage.as_dict(self.s),
            "model": {"deployment": self.s.chat_deployment, "prompt_template": out.template, "prompt_version": out.version,
                      **{k: v for k, v in out.params.items() if k in ("temperature", "top_p", "max_tokens", "top_k", "threshold")}},
            "disclaimer": self.s.disclaimer,
            "correlation_id": correlation_id_var.get(),
            "latency_ms": latency,
        }
        self.audit.write({
            **base_audit, "request_type": chk.intent, "prompt_template": out.template, "prompt_version": out.version,
            "temperature": out.params.get("temperature"), "top_p": out.params.get("top_p"), "max_tokens": out.params.get("max_tokens"),
            "prompt_tokens": usage.prompt_tokens, "completion_tokens": usage.completion_tokens, "total_tokens": usage.total_tokens,
            "embedding_tokens": usage.embedding_tokens, "estimated_cost_usd": usage.cost_usd(self.s), "latency_ms": latency,
            "retrieved_sources": [{"document": s["document"], "page": s["page"], "score": s["score"]} for s in out.sources],
            "top_score": max((r["score"] for r in out.debug.get("retrieved", [])), default=None),
            "guardrail_outcome": guardrail_outcome, "guardrail_checks": chk.checks, "pii_types": chk.pii_types,
            "masked_question": chk.masked_text[:500], "response_type": out.type, "answer_preview": answer[:200],
            "confidence": out.confidence, "escalated": bool(out.escalation_reason), "escalation_reason": out.escalation_reason,
            "tool_calls": out.tool_calls, "error_code": out.error_code,
        })
        log_event("ai_request_completed", type=out.type, guardrail_outcome=guardrail_outcome, latency_ms=latency, **{
            f"usage_{k}": v for k, v in usage.as_dict(self.s).items()})
        if out.debug:
            response["debug"] = out.debug  # stripped by main.py for non-experiment calls
        return response
