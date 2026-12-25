import json
import logging
import re
from typing import Dict, Any, List
from pydantic import BaseModel, Field
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from app.core.config import settings
from app.graphs.rag_graph import is_transient_llm_error

logger = logging.getLogger(__name__)

_NEGATION_PREFIX_RE = re.compile(
    r"\b(?:not|no|never|neither|nor|without|cannot|can't|couldn't|didn't|doesn't|isn't|aren't|wasn't|weren't|won't|wouldn't|false|incorrect)\b",
    re.IGNORECASE,
)


class FaithfulnessJudgment(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    reasoning: str = ""
    unsupported_claims: List[str] = Field(default_factory=list)


class RelevanceJudgment(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    reasoning: str = ""


class CombinedTriadJudgment(BaseModel):
    faithfulness_score: float = Field(ge=0.0, le=1.0)
    faithfulness_reasoning: str = ""
    unsupported_claims: List[str] = Field(default_factory=list)
    answer_relevance_score: float = Field(ge=0.0, le=1.0)
    answer_relevance_reasoning: str = ""
    context_relevance_score: float = Field(ge=0.0, le=1.0)
    context_relevance_reasoning: str = ""


def _extract_content_str(val: Any) -> str:
    if isinstance(val, str):
        return val
    if isinstance(val, list):
        parts: List[str] = []
        for p in val:
            if isinstance(p, dict) and "text" in p:
                parts.append(str(p["text"]))
            else:
                parts.append(str(p))
        return "\n".join(parts)
    return str(val) if val is not None else ""


def _parse_json_object(raw: str) -> Dict[str, Any]:
    cleaned = raw.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    if cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    cleaned = cleaned.strip()
    try:
        parsed = json.loads(cleaned, strict=False)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    match = re.search(r"\{[\s\S]*\}", cleaned)
    if match:
        parsed = json.loads(match.group(0), strict=False)
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("Judge response did not contain a valid JSON object.")


def _clamp_score(val: Any) -> float:
    return max(0.0, min(1.0, float(val)))


def get_eval_llm() -> ChatGoogleGenerativeAI:
    """
    Returns an instance of Gemini configured for deterministic evaluation.
    Supports an independent judge model via EVAL_GEMINI_MODEL to reduce self-judging bias.
    """
    judge_model = settings.EVAL_GEMINI_MODEL or settings.GEMINI_MODEL
    return ChatGoogleGenerativeAI(
        model=judge_model,
        google_api_key=settings.GOOGLE_API_KEY,
        temperature=0.0,
    )


async def _invoke_structured_or_json(llm: Any, schema: Any, messages: List[Any]) -> Any:
    """
    Attempts structured output first; re-raises transient errors (429/timeout) immediately
    so we never double-call Gemini under rate-limit pressure, falling back to raw JSON
    only for schema/parsing incompatibilities.
    """
    try:
        structured = llm.with_structured_output(schema)
        res = await structured.ainvoke(messages)
        if isinstance(res, schema):
            return res
    except Exception as struct_err:
        if is_transient_llm_error(struct_err):
            raise

    resp = await llm.ainvoke(messages)
    return _parse_json_object(_extract_content_str(getattr(resp, "content", resp)))


async def evaluate_faithfulness(question: str, context: List[str], answer: str) -> Dict[str, Any]:
    """
    RAG Triad Metric 1: Faithfulness / Groundedness.
    Returns score=None on judge errors rather than silently inflating scores.
    """
    llm = get_eval_llm()
    context_str = "\n\n".join(context) if context else "No context retrieved."

    system_prompt = (
        "You are an impartial, strict RAG evaluation judge. Your task is to evaluate the Faithfulness "
        "(groundedness) of an AI assistant's answer relative to the provided context documents.\n"
        "Check if every single factual claim in the answer is backed by the context.\n"
        "If the answer correctly states that context does not contain enough information, score 1.0.\n"
        'Return JSON: {"score": 0.0..1.0, "reasoning": "...", "unsupported_claims": [...]}'
    )

    user_prompt = (
        f"QUESTION: {question}\n\n"
        f"CONTEXT DOCUMENTS:\n{context_str}\n\n"
        f"ASSISTANT ANSWER:\n{answer}\n\n"
        "Evaluate faithfulness (0.0 to 1.0):"
    )

    messages = [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
    try:
        out = await _invoke_structured_or_json(llm, FaithfulnessJudgment, messages)
        if isinstance(out, FaithfulnessJudgment):
            return {
                "score": _clamp_score(out.score),
                "reasoning": out.reasoning,
                "unsupported_claims": out.unsupported_claims,
                "error": None,
            }
        return {
            "score": _clamp_score(out["score"]),
            "reasoning": str(out.get("reasoning", "")),
            "unsupported_claims": list(out.get("unsupported_claims", [])),
            "error": None,
        }
    except Exception as e:
        logger.warning(f"Faithfulness evaluation error: {e}")
        return {
            "score": None,
            "reasoning": f"Judge error: {e}",
            "unsupported_claims": [],
            "error": str(e),
        }


async def evaluate_answer_relevance(question: str, ground_truth: str, answer: str) -> Dict[str, Any]:
    """RAG Triad Metric 2: Answer Relevance."""
    llm = get_eval_llm()

    system_prompt = (
        "You are an impartial RAG evaluation judge. Your task is to evaluate Answer Relevance and Completeness.\n"
        "Compare the assistant's answer against the target question and reference ground truth answer.\n"
        'Return JSON: {"score": 0.0..1.0, "reasoning": "..."}'
    )

    user_prompt = (
        f"USER QUESTION: {question}\n\n"
        f"GROUND TRUTH REFERENCE: {ground_truth}\n\n"
        f"GENERATED ANSWER: {answer}\n\n"
        "Evaluate answer relevance (0.0 to 1.0):"
    )

    messages = [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
    try:
        out = await _invoke_structured_or_json(llm, RelevanceJudgment, messages)
        if isinstance(out, RelevanceJudgment):
            return {"score": _clamp_score(out.score), "reasoning": out.reasoning, "error": None}
        return {"score": _clamp_score(out["score"]), "reasoning": str(out.get("reasoning", "")), "error": None}
    except Exception as e:
        logger.warning(f"Relevance evaluation error: {e}")
        return {"score": None, "reasoning": f"Judge error: {e}", "error": str(e)}


async def evaluate_context_relevance(question: str, context: List[str]) -> Dict[str, Any]:
    """RAG Triad Metric 3: Context Relevance / Retrieval Precision."""
    if not context:
        return {"score": 0.0, "reasoning": "No context passages were retrieved.", "error": None}

    llm = get_eval_llm()
    context_str = "\n\n".join(context)

    system_prompt = (
        "You are an impartial RAG retrieval judge. Your task is to score Context Relevance (Retrieval Precision).\n"
        "Determine what fraction of the retrieved context is relevant and useful for answering the question.\n"
        'Return JSON: {"score": 0.0..1.0, "reasoning": "..."}'
    )

    user_prompt = (
        f"QUESTION: {question}\n\n"
        f"RETRIEVED CONTEXT:\n{context_str}\n\n"
        "Evaluate context relevance (0.0 to 1.0):"
    )

    messages = [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
    try:
        out = await _invoke_structured_or_json(llm, RelevanceJudgment, messages)
        if isinstance(out, RelevanceJudgment):
            return {"score": _clamp_score(out.score), "reasoning": out.reasoning, "error": None}
        return {"score": _clamp_score(out["score"]), "reasoning": str(out.get("reasoning", "")), "error": None}
    except Exception as e:
        logger.warning(f"Context relevance evaluation error: {e}")
        return {"score": None, "reasoning": f"Judge error: {e}", "error": str(e)}


def _normalize_fact_text(text: str) -> str:
    """Normalizes numeric commas, trailing .0 decimals, currency spacing, and whitespace."""
    norm = text.lower()
    # Normalize commas inside numbers ($1,000 -> $1000, 250,000 -> 250000)
    norm = re.sub(r"(?<=\d),(?=\d)", "", norm)
    # Normalize trailing .0 on percentages/numbers (30.0% -> 30%)
    norm = re.sub(r"(\d+)\.0+(?=%|\b)", r"\1", norm)
    # Collapse whitespace and normalize dashes
    norm = norm.replace("–", "-").replace("—", "-")
    norm = re.sub(r"\s+", " ", norm).strip()
    return norm


def _fact_present_without_negation(fact: str, answer_norm: str) -> bool:
    fact_norm = _normalize_fact_text(fact)
    if not fact_norm:
        return True

    # Allow matching with or without leading currency symbol ($1000 <-> 1000)
    candidates = [fact_norm]
    stripped_currency = fact_norm.lstrip("$€£").strip()
    if stripped_currency and stripped_currency != fact_norm:
        candidates.append(stripped_currency)

    fact_is_negative = bool(_NEGATION_PREFIX_RE.search(fact_norm))

    for cand in candidates:
        start = 0
        while True:
            idx = answer_norm.find(cand, start)
            if idx == -1:
                break
            # If the expected fact itself is affirmative, reject matches immediately preceded by negation
            if not fact_is_negative:
                window_start = max(0, idx - 24)
                prefix_window = answer_norm[window_start:idx]
                # Stop window at clause boundaries so earlier sentences don't cause false negation
                for sep in (".", ";", "\n", ","):
                    if sep in prefix_window:
                        prefix_window = prefix_window.rsplit(sep, 1)[-1]
                if _NEGATION_PREFIX_RE.search(prefix_window):
                    start = idx + len(cand)
                    continue
            return True
    return False


def evaluate_fact_recall(key_facts: List[str], answer: str) -> float:
    """
    Computes normalized, negation-aware recall of golden key facts in the generated answer.
    Handles formatting variants ($1,000 vs 1000, 30.0% vs 30%) and avoids counting
    explicitly negated affirmative facts ("not 30%").
    """
    if not key_facts:
        return 1.0
    ans_norm = _normalize_fact_text(answer)
    matched = sum(1 for fact in key_facts if _fact_present_without_negation(fact, ans_norm))
    return round(matched / len(key_facts), 3)


async def evaluate_rag_triad(
    question: str,
    context: List[str],
    ground_truth: str,
    answer: str,
) -> Dict[str, Any]:
    """
    Evaluates all three RAG Triad metrics (Faithfulness, Answer Relevance, Context Relevance)
    in a single deterministic structured LLM call — 3x faster and 67% fewer judge requests.
    """
    llm = get_eval_llm()
    context_str = "\n\n".join(context) if context else "No context retrieved."

    system_prompt = (
        "You are an impartial, strict RAG evaluation judge. Score all three RAG Triad metrics from 0.0 to 1.0:\n"
        "1. faithfulness_score: Are all factual claims in ASSISTANT ANSWER strictly supported by CONTEXT DOCUMENTS? "
        "(If the answer rightly states context lacks the info, score 1.0.)\n"
        "2. answer_relevance_score: How completely and accurately does ASSISTANT ANSWER match GROUND TRUTH REFERENCE?\n"
        "3. context_relevance_score: What fraction of CONTEXT DOCUMENTS is relevant and useful for answering QUESTION? "
        "(If no context was retrieved, score 0.0.)\n"
        "Return ONLY valid JSON with keys: faithfulness_score, faithfulness_reasoning, unsupported_claims, "
        "answer_relevance_score, answer_relevance_reasoning, context_relevance_score, context_relevance_reasoning."
    )

    user_prompt = (
        f"QUESTION: {question}\n\n"
        f"CONTEXT DOCUMENTS:\n{context_str}\n\n"
        f"GROUND TRUTH REFERENCE: {ground_truth}\n\n"
        f"ASSISTANT ANSWER:\n{answer}\n\n"
        "Return strict RAG Triad evaluation JSON:"
    )

    messages = [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
    try:
        out = await _invoke_structured_or_json(llm, CombinedTriadJudgment, messages)
        if isinstance(out, CombinedTriadJudgment):
            return {
                "faithfulness": {
                    "score": _clamp_score(out.faithfulness_score),
                    "reasoning": out.faithfulness_reasoning,
                    "unsupported_claims": out.unsupported_claims,
                    "error": None,
                },
                "answer_relevance": {
                    "score": _clamp_score(out.answer_relevance_score),
                    "reasoning": out.answer_relevance_reasoning,
                    "error": None,
                },
                "context_relevance": {
                    "score": 0.0 if not context else _clamp_score(out.context_relevance_score),
                    "reasoning": out.context_relevance_reasoning,
                    "error": None,
                },
            }

        return {
            "faithfulness": {
                "score": _clamp_score(out["faithfulness_score"]),
                "reasoning": str(out.get("faithfulness_reasoning", "")),
                "unsupported_claims": list(out.get("unsupported_claims", [])),
                "error": None,
            },
            "answer_relevance": {
                "score": _clamp_score(out["answer_relevance_score"]),
                "reasoning": str(out.get("answer_relevance_reasoning", "")),
                "error": None,
            },
            "context_relevance": {
                "score": 0.0 if not context else _clamp_score(out["context_relevance_score"]),
                "reasoning": str(out.get("context_relevance_reasoning", "")),
                "error": None,
            },
        }
    except Exception as e:
        logger.warning(f"Combined RAG Triad evaluation error: {e}")
        err_msg = str(e)
        return {
            "faithfulness": {"score": None, "reasoning": f"Judge error: {err_msg}", "unsupported_claims": [], "error": err_msg},
            "answer_relevance": {"score": None, "reasoning": f"Judge error: {err_msg}", "error": err_msg},
            "context_relevance": {"score": None, "reasoning": f"Judge error: {err_msg}", "error": err_msg},
        }
