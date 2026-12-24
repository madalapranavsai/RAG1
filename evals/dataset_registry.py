import json
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

EVALS_DIR = Path(__file__).resolve().parent
DATASETS_DIR = EVALS_DIR / "datasets"
CORE_DATASET_PATH = EVALS_DIR / "benchmark_dataset.json"


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1)


class BenchmarkCase(BaseModel):
    id: str = Field(min_length=3, max_length=64)
    category: str = Field(min_length=2, max_length=64)
    difficulty: Literal["easy", "medium", "hard"] = "medium"
    question: str = Field(min_length=5)
    chat_history: List[ChatTurn] = Field(default_factory=list)
    context_documents: List[str] = Field(default_factory=list)
    distractor_documents: List[str] = Field(default_factory=list)
    ground_truth_answer: str = Field(min_length=5)
    key_facts: List[str] = Field(default_factory=list)
    expected_crag_action: Literal["relevant", "rewrite", "fallback"] = "relevant"


SUITE_REGISTRY: Dict[str, Dict[str, Any]] = {
    "core": {
        "name": "Core Enterprise Benchmark",
        "description": "DocuMind architecture, financials, compliance, slides, tabular analysis, and conversational follow-ups.",
        "path": CORE_DATASET_PATH,
    },
    "financial": {
        "name": "Financial Filings & Quantitative Tables",
        "description": "10-K statements, SaaS cohort metrics, YoY margin reconciliations, fiscal-year distractors, and abstention.",
        "path": DATASETS_DIR / "financial_10k_tables.json",
    },
    "legal": {
        "name": "Legal Contracts & Regulatory Compliance",
        "description": "MSA/DPA clause lookups, amendment precedence conflicts, SOC 2/HIPAA/EU AI Act deadlines, and liability caps.",
        "path": DATASETS_DIR / "legal_contracts_compliance.json",
    },
    "devops": {
        "name": "DevOps Runbooks & Incident Postmortems",
        "description": "Exact error-code lookups (BM25 stress), Kubernetes/Postgres runbooks, SRE postmortems, and multi-hop root causes.",
        "path": DATASETS_DIR / "devops_runbooks_incidents.json",
    },
    "healthcare": {
        "name": "Healthcare & Clinical Research Protocols",
        "description": "Phase III trial tables, dosing/exclusion criteria, compound ID lookups, HIPAA safeguards, and off-label refusal.",
        "path": DATASETS_DIR / "healthcare_clinical_research.json",
    },
    "adversarial": {
        "name": "Adversarial, Prompt Injection & Hard Distractors",
        "description": "Embedded indirect prompt injections, superseded policy conflicts, near-miss entity decoys, and strict abstention.",
        "path": DATASETS_DIR / "adversarial_security_rag.json",
    },
}


def _load_raw_suite(suite_key: str) -> List[Dict[str, Any]]:
    if suite_key not in SUITE_REGISTRY:
        valid = ", ".join(["all", *SUITE_REGISTRY.keys()])
        raise ValueError(f"Unknown dataset suite '{suite_key}'. Valid options: {valid}")

    path = Path(SUITE_REGISTRY[suite_key]["path"])
    if not path.exists():
        return []

    with open(path, "r", encoding="utf-8") as f:
        raw_items = json.load(f)

    validated: List[Dict[str, Any]] = []
    for item in raw_items:
        parsed = BenchmarkCase.model_validate(item)
        dumped = parsed.model_dump()
        dumped["suite"] = suite_key
        validated.append(dumped)
    return validated


def load_dataset(suite: str = "all", dataset_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """
    Loads and schema-validates a named benchmark suite, 'all' suites combined,
    or an explicit custom JSON dataset path.
    """
    if dataset_path is not None:
        with open(dataset_path, "r", encoding="utf-8") as f:
            raw_items = json.load(f)
        out: List[Dict[str, Any]] = []
        for item in raw_items:
            dumped = BenchmarkCase.model_validate(item).model_dump()
            dumped.setdefault("suite", dataset_path.stem)
            out.append(dumped)
        return out

    if suite == "all":
        merged: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()
        for key in SUITE_REGISTRY:
            for case in _load_raw_suite(key):
                if case["id"] in seen_ids:
                    raise ValueError(f"Duplicate benchmark case ID '{case['id']}' across suites.")
                seen_ids.add(case["id"])
                merged.append(case)
        return merged

    return _load_raw_suite(suite)


def list_datasets() -> List[Dict[str, Any]]:
    """Returns metadata and statistics for every registered benchmark suite plus the 'all' mega-suite."""
    suites: List[Dict[str, Any]] = []
    total_cases = 0
    total_distractors = 0
    all_categories: set[str] = set()

    for key, meta in SUITE_REGISTRY.items():
        cases = _load_raw_suite(key)
        categories = sorted({c["category"] for c in cases})
        difficulties = {
            lvl: sum(1 for c in cases if c.get("difficulty") == lvl)
            for lvl in ("easy", "medium", "hard")
        }
        distractor_count = sum(len(c.get("distractor_documents", [])) for c in cases)
        total_cases += len(cases)
        total_distractors += distractor_count
        all_categories.update(categories)

        suites.append(
            {
                "id": key,
                "name": meta["name"],
                "description": meta["description"],
                "case_count": len(cases),
                "distractor_count": distractor_count,
                "categories": categories,
                "difficulties": difficulties,
            }
        )

    all_entry = {
        "id": "all",
        "name": "All Suites Combined (Full Multi-Domain Stress Test)",
        "description": "Merges every domain suite and hard distractor into one shared multi-document retrieval haystack.",
        "case_count": total_cases,
        "distractor_count": total_distractors,
        "categories": sorted(all_categories),
        "difficulties": {
            lvl: sum(s["difficulties"][lvl] for s in suites)
            for lvl in ("easy", "medium", "hard")
        },
    }
    return [all_entry, *suites]
