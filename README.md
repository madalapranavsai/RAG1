# DocuMind v2.0 — Multi-Tenant Corrective RAG SaaS

[![Python 3.12](https://img.shields.io/badge/Python-3.12+-blue.svg)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.141+-009688.svg)](https://fastapi.tiangolo.com)
[![React 19](https://img.shields.io/badge/React-19.2-61DAFB.svg)](https://react.dev)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-4.3-38B2AC.svg)](https://tailwindcss.com)
[![LangGraph](https://img.shields.io/badge/LangGraph-CRAG_StateGraph-FF9900.svg)](https://langchain-ai.github.io/langgraph/)
[![Supabase pgvector](https://img.shields.io/badge/Supabase-pgvector_Hybrid_RRF-3ECF8E.svg)](https://supabase.com)
[![Google Gemini](https://img.shields.io/badge/LLM-Google_Gemini_2.5-4285F4.svg)](https://aistudio.google.com)
[![Pytest](https://img.shields.io/badge/Tests-28%2F28_Passing-22c55e.svg)](tests/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

DocuMind is a hardened, multi-tenant Retrieval-Augmented Generation (RAG) platform featuring **Hybrid Search (pgvector HNSW + PostgreSQL `tsvector` RRF)**, **Local ONNX Cross-Encoder Reranking**, **Structured Corrective RAG (CRAG)**, **Real-Time SSE Token Streaming**, **Document-Scoped Inquiry**, **Multi-Workspace Isolation**, **A2UI Generative Figures**, and a **100-Case / 6-Suite Multi-Domain Evaluation Framework** — wrapped in a **Swiss & Archival Editorial Design System** built with React 19.

---

## Interactive Architecture & Data Flow

[![DocuMind Interactive Architecture](https://prlens.dev/c/vyu4IWxy5Uvg9juqLrIQJA.svg)](https://prlens.dev/c/vyu4IWxy5Uvg9juqLrIQJA)

> **Interactive Canvas**: Open [https://prlens.dev/c/vyu4IWxy5Uvg9juqLrIQJA](https://prlens.dev/c/vyu4IWxy5Uvg9juqLrIQJA) for the interactive multi-view diagram and guided walkthrough.

```mermaid
flowchart TD
    User([User Query / File Upload]) --> UI[Swiss Editorial UI · React 19 + SSE Streaming]
    UI --> API[FastAPI Hardened Multi-Tenant API · CSRF / Rate Limits / Quotas]

    subgraph Ingestion [Section-Aware Ingestion Pipeline · 15MB Cap + Magic-Byte & Zip-Bomb Guards]
        API --> Extractor[Extractors: PDF, DOCX, XLSX, PPTX, CSV, JSON, HTML, TXT, MD]
        Extractor --> Chunker[Embedding-Aligned Chunker · 900 chars / 180 overlap + Page/Slide/Sheet Provenance]
        Chunker --> Embedder[FastEmbed ONNX · all-MiniLM-L6-v2 384d]
        Embedder --> VectorDB[(Supabase PostgreSQL · pgvector HNSW + tsvector GIN)]
    end

    subgraph StateGraph [LangGraph Corrective RAG · Async SSE Pipeline]
        API --> QNode[Rewrite Query Node · Conversational Disambiguation]
        QNode --> RetNode[Hybrid Search Node · pgvector Cosine + Postgres FTS via RRF]
        RetNode --> RerankNode[Cross-Encoder Reranker · Xenova/ms-marco-MiniLM-L-6-v2]
        RerankNode --> GradeNode{Structured CRAG Grader · 800-char Excerpts}
        GradeNode -- Not Relevant --> TransformNode[CRAG Query Transformation]
        TransformNode --> RetNode
        GradeNode -- Relevant --> FmtNode[Format Context · Untrusted-Data Delimiters]
        FmtNode --> GenNode[Gemini 2.5 Streaming · Inline Citations + A2UI Widgets]
        GenNode --> TrackNode[Persist Verified Citations, ui_payload & Full Token Metering]
    end

    TrackNode --> Output([Streaming Synthesis Dossier + Clickable Citations + Sanitized A2UI Figures])
```

---

## Production Quality Benchmarks (100 Cases · 6 Suites · 13 Hard Distractors)

DocuMind's evaluation harness ([`evals/run_eval.py`](file:///Users/pranavsaimadala/Documents/new/RAG/evals/run_eval.py)) and schema-validated dataset registry ([`evals/dataset_registry.py`](file:///Users/pranavsaimadala/Documents/new/RAG/evals/dataset_registry.py)) benchmark **real end-to-end retrieval** across **100 golden cases + 13 explicit hard-negative distractors (135 indexed chunks)** in a single shared multi-domain haystack — not mocked oracle chunks.

### 1. Full 100-Case Shared-Corpus Retrieval Benchmark (Hybrid RRF + Cross-Encoder Reranking)

Evaluated locally across all 82 standalone relevant queries competing against all 135 chunks (including superseded policy versions, near-miss product tiers, adjacent error codes, and prior-year filings):

| Domain Suite | File | Cases | Hard Distractors | Queries (`n`) | Hit@1 | Recall@5 | Avg Retrieval Latency |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Core Enterprise** (`core`) | [`benchmark_dataset.json`](file:///Users/pranavsaimadala/Documents/new/RAG/evals/benchmark_dataset.json) | 25 | 0 | 19 | 73.7% (`14/19`) | **100.0%** (`19/19`) | 222.3 ms |
| **Financial 10-K & Cohorts** (`financial`) | [`financial_10k_tables.json`](file:///Users/pranavsaimadala/Documents/new/RAG/evals/datasets/financial_10k_tables.json) | 15 | 2 | 13 | **92.3%** (`12/13`) | **100.0%** (`13/13`) | 218.1 ms |
| **Legal & Compliance** (`legal`) | [`legal_contracts_compliance.json`](file:///Users/pranavsaimadala/Documents/new/RAG/evals/datasets/legal_contracts_compliance.json) | 15 | 3 | 13 | **100.0%** (`13/13`) | **100.0%** (`13/13`) | 210.2 ms |
| **DevOps & Incident Runbooks** (`devops`) | [`devops_runbooks_incidents.json`](file:///Users/pranavsaimadala/Documents/new/RAG/evals/datasets/devops_runbooks_incidents.json) | 15 | 2 | 13 | **100.0%** (`13/13`) | **100.0%** (`13/13`) | 340.5 ms |
| **Healthcare & Clinical Trials** (`healthcare`) | [`healthcare_clinical_research.json`](file:///Users/pranavsaimadala/Documents/new/RAG/evals/datasets/healthcare_clinical_research.json) | 15 | 1 | 13 | **92.3%** (`12/13`) | **100.0%** (`13/13`) | 230.4 ms |
| **Adversarial & Prompt Injection** (`adversarial`) | [`adversarial_security_rag.json`](file:///Users/pranavsaimadala/Documents/new/RAG/evals/datasets/adversarial_security_rag.json) | 15 | 5 | 11 | **90.9%** (`10/11`) | **100.0%** (`11/11`) | 202.2 ms |
| **Combined Mega-Suite (`all`)** | All 6 Suites (135 Chunks) | **100** | **13** | **82** | **90.2%** (`74/82`) | **100.0%** (`82/82`) | **237.3 ms** |

### 2. Live Stratified E2E RAG Triad Certification (`evals/reports/latest_eval.json`)

Stratified across all 6 suites (`tc-001`, `fin-001`, `leg-001`, `ops-001`, `med-001`, `adv-001` including embedded indirect prompt injection defense) against the full 135-chunk corpus using strict fail-closed LLM-as-a-Judge scoring (`score=null` on judge errors, zero fake fallbacks):

| Metric | Target Threshold | Latest E2E Result | Evaluation Mechanism |
| :--- | :---: | :---: | :--- |
| **Faithfulness (Groundedness)** | $\ge 80.0\%$ | **100.0%** | Strict structured LLM judge checking every claim against retrieved chunks |
| **Answer Relevance** | $\ge 80.0\%$ | **100.0%** | Completeness & accuracy against gold reference answers |
| **Context Relevance** | $\ge 70.0\%$ | **100.0%** | Relevance precision of CRAG-retained passages from the 135-chunk corpus |
| **Retrieval Recall@5** | $\ge 90.0\%$ | **100.0%** | Gold passage surfaced in top-5 hybrid + cross-encoder reranked results |
| **Fact Recall** | $\ge 70.0\%$ | **90.3%** | Verifiable assertion matching of golden key facts |
| **CRAG Routing Accuracy** | $\ge 90.0\%$ | **100.0%** | Accuracy of relevance grading, query rewriting, and fallback routing |
| **Composite Quality Score** | $\ge 75.0\%$ | **100.0%** | Mean across RAG Triad dimensions with **0 Judge Errors** (**PASSED**) |
| **Average End-to-End Latency** | $< 5.0\text{s}$ | **4.68s** | Full hybrid retrieval + reranking + structured CRAG grading + synthesis |

### Running Quality Evals & Automated Tests
```bash
# List all registered benchmark suites
.venv/bin/python evals/run_eval.py --list-suites

# Run stratified E2E evaluation across all 6 suites (real hybrid + rerank corpus)
.venv/bin/python evals/run_eval.py --suite all --sample-size 12 --mode e2e --fail-under 0.75

# Run a single domain suite (core | financial | legal | devops | healthcare | adversarial)
.venv/bin/python evals/run_eval.py --suite adversarial --mode e2e

# Run the full 28-test pytest suite (API contracts, security hardening, ingestion, 100-case Recall@5)
.venv/bin/pytest
```
- **Web Dashboard**: Select any suite & sample size, inspect judge diagnostics, and trigger authenticated runs at `/evals`.

---

## Core Capabilities (v2.0)

### 1. Hybrid Search + Cross-Encoder Reranking + Structured CRAG
- **Embedding-Aligned Chunking**: 900-char chunks with 180-char overlap fit cleanly inside `all-MiniLM-L6-v2`'s 256-token window (eliminating silent truncation) while preserving real `source_page` / `source_label` (`Page X`, `Slide X`, `Sheet: Name`, sticky CSV/Excel headers).
- **Hybrid RRF Retrieval**: Combines `pgvector` HNSW cosine similarity with PostgreSQL `tsvector` GIN full-text ranking via Reciprocal Rank Fusion (`match_chunks_hybrid`), with automatic fallback to `match_chunks` if not yet migrated.
- **Local Cross-Encoder Reranking**: Reranks top 15 candidates down to top 5 using FastEmbed ONNX (`Xenova/ms-marco-MiniLM-L-6-v2`, ~80MB, zero inference cost).
- **Structured CRAG**: Gemini structured outputs grade 800-char excerpts, broaden/re-retrieve on low relevance, persist only CRAG-verified citations + `ui_payload`, and meter tokens across every node.

### 2. Real-Time SSE Streaming, Document Scoping & Multi-Workspace
- **SSE Streaming (`POST /api/chat/sessions/:id/messages/stream`)**: Streams live pipeline stages (*Disambiguating → Searching → Grading → Synthesizing*), emits verified citations upfront, streams tokens live with `AbortController` cancellation, and renders clickable inline `[1]`, `[2]` citation chips.
- **Document-Scoped Inquiry**: Filter chat or Retrieval Sandbox queries to specific ready documents via `document_ids`.
- **Multi-Workspace Switcher**: Create, switch between, and invite members to isolated tenant workspaces directly from the sidebar (`dm_workspace_id` validated against `workspace_members` on every request).

### 3. Security Hardening (Audited via Cloudflare `security-audit` Methodology)
- **Strict Path Traversal & CSP Controls**: Canonical `Path.resolve().is_relative_to(...)` SPA static serving, disabled `/docs`/`/redoc` in production, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, strict `Content-Security-Policy` (`frame-ancestors 'none'`), HSTS, and `Cache-Control: no-store` on `/api/*`.
- **XSS & Formula Injection Defense**: Mermaid `securityLevel: 'strict'` + deterministic DOM SVG sanitization in [`MermaidWidget.tsx`](file:///Users/pranavsaimadala/Documents/new/RAG/frontend/src/components/a2ui/MermaidWidget.tsx), plus TSV spreadsheet formula neutralization in [`TableWidget.tsx`](file:///Users/pranavsaimadala/Documents/new/RAG/frontend/src/components/a2ui/TableWidget.tsx).
- **Defense-in-Depth Multi-Tenancy**: `is_workspace_member()` enforced inside `SECURITY DEFINER` vector RPCs, per-user + per-workspace chat isolation, fail-closed Supabase anon client, same-origin CSRF enforcement on cookie-authenticated mutations, and `<untrusted_document_context>` prompt-injection delimiters.
- **Upload & Quota Protection**: 64KB streaming upload reads capped at 15MB, server-owned MIME allowlist, PDF/OOXML magic-byte + 50MB/1000-entry ZIP decompression-bomb guards, sliding-window rate limiters (`429`), workspace document/token quota enforcement, and unprivileged non-root Docker runtime (`USER appuser`).

### 4. Swiss & Archival Editorial UI + A2UI Generative Figures
- **Archival Palette & Typography**: Warm paper/bone surfaces (`#faf9f5`, `#f4f3ee`, `#ffffff`), hairline borders (`#e5e3dc`), `Source Serif 4`, `Public Sans`, and `JetBrains Mono` tabular figures.
- **A2UI Figures**: Dynamic Metric Cards, searchable/exportable Structured Ledgers, sanitized Mermaid System Blueprints, Timelines, and Chart.js Trend/Bar Charts.

---

## Repository Structure

```text
├── app/                              # FastAPI v2.0 backend & LangGraph CRAG engine
│   ├── api/
│   │   ├── auth.py                   # Cookie/Bearer auth, rate limits, workspace resolution
│   │   ├── chat.py                   # User+workspace isolated sessions & SSE streaming
│   │   ├── documents.py              # Streaming uploads, magic-byte/zip-bomb checks & search
│   │   ├── evals.py                  # Authenticated dataset registry, eval trigger & history
│   │   ├── retrieval.py              # Hybrid pgvector+FTS RRF + cross-encoder reranking
│   │   ├── usage.py                  # Workspace quota limits & full token audit ledger
│   │   └── workspaces.py             # Multi-workspace creation, switching & member invites
│   ├── core/
│   │   ├── config.py                 # Env-driven Settings (chunking, reranker, quotas)
│   │   ├── limits.py                 # Sliding-window rate limiters & quota enforcers
│   │   └── supabase.py               # Fail-closed anon & service-role Supabase clients
│   ├── graphs/
│   │   └── rag_graph.py              # LangGraph CRAG StateGraph + async SSE pipeline
│   ├── services/
│   │   ├── chunker.py                # Section-aware 900-char chunking + sticky headers
│   │   ├── embeddings.py             # Thread-safe FastEmbed ONNX / Gemini embeddings
│   │   ├── evaluator.py              # Single-call combined strict LLM-as-a-Judge RAG Triad
│   │   ├── ingestion.py              # 10-format extractors + ZIP bomb guard + provenance
│   │   ├── llm.py                    # Google Gemini LangChain client
│   │   └── reranker.py               # Local FastEmbed ONNX Cross-Encoder reranker
│   └── main.py                       # FastAPI app, CSRF/security headers, safe SPA serving
├── evals/                            # 100-case / 6-suite multi-domain benchmark framework
│   ├── benchmark_dataset.json        # Core Enterprise suite (25 cases)
│   ├── dataset_registry.py           # Pydantic schema validator & suite registry
│   ├── datasets/                     # financial, legal, devops, healthcare, adversarial (75 cases)
│   ├── reports/latest_eval.json      # Latest verified E2E RAG Triad report
│   └── run_eval.py                   # Multi-suite CLI runner (stratified e2e / oracle)
├── frontend/                         # React 19 + Vite + Tailwind CSS v4 Swiss Editorial SPA
│   └── src/
│       ├── api/client.ts             # Cookie-authenticated API + SSE stream client
│       ├── components/               # Archival Layout, Workspace Switcher & A2UI widgets
│       └── pages/                    # Dashboard, Documents/Sandbox, Chat, Usage, Evals, Auth
├── supabase/migrations/              # Ordered idempotent PostgreSQL + pgvector migrations
│   ├── 20260716000000_init.sql
│   ├── 20260716000100_auth_triggers.sql
│   ├── 20260716000200_rls_policies.sql
│   ├── 20260716000300_storage_policies.sql
│   ├── 20260716000400_hybrid_search.sql
│   ├── 20260716000500_eval_runs.sql
│   └── 20260716000600_security_hardening.sql
├── tests/                            # 28-test pytest suite (contracts, security, 100-case Recall@5)
├── .github/workflows/ci.yml          # GitHub Actions CI (pytest + frontend build/lint)
├── Dockerfile                        # Multi-stage hardened non-root container
└── render.yaml                       # 1-click Render deployment blueprint
```

---

## REST API Reference

Interactive Swagger/ReDoc docs are served at `/docs` and `/redoc` in development (automatically disabled when `ENVIRONMENT=production`):

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Service liveness/readiness check with `X-Request-ID` & latency header |
| `POST` | `/api/auth/signup` / `/login` / `/logout` | Rate-limited tenant authentication with HTTP-only `Secure`/`SameSite=Lax` cookies |
| `GET` | `/api/auth/me` | Active user profile, active workspace, and accessible workspaces list |
| `GET` / `POST` | `/api/workspaces` | List or create tenant workspaces |
| `POST` | `/api/workspaces/:id/switch` | Switch active workspace (`dm_workspace_id` verified against membership) |
| `POST` | `/api/workspaces/:id/members` | Owner-only workspace member addition |
| `GET` / `POST` / `DELETE` | `/api/documents` / `/upload` / `/:id` | List, upload (15MB, magic-byte & zip-bomb validated), and delete workspace documents |
| `POST` | `/api/documents/search` | Hybrid RRF + optional cross-encoder reranking Retrieval Sandbox endpoint |
| `GET` / `POST` / `DELETE` | `/api/chat/sessions` | User- and workspace-isolated inquiry dossier threads |
| `POST` | `/api/chat/sessions/:id/messages/stream` | Real-time SSE streaming CRAG stages, citations, and Gemini tokens (supports `document_ids`) |
| `GET` | `/api/usage/stats` | Accurate workspace token/document/chunk quotas and audit event ledger |
| `GET` / `POST` | `/api/evals/datasets` / `/latest` / `/history` / `/trigger` | Authenticated multi-suite benchmark metadata, results, history, and background execution |

---

## Local Setup Instructions

### Prerequisites
- Python 3.12+ & Node.js 22+
- Free Google Gemini API Key ([Google AI Studio](https://aistudio.google.com/))
- Free Supabase project ([Supabase.com](https://supabase.com/))

### Step 1: Clone & Install Python Dependencies
```bash
git clone https://github.com/madalapranavsai/RAG1.git
cd RAG1

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
```

### Step 2: Initialize Supabase Database
Open your Supabase **SQL Editor** and execute the migrations in `supabase/migrations/` in numeric order (`20260716000000_init.sql` through `20260716000600_security_hardening.sql`).

### Step 3: Configure Environment
```bash
cp .env.example .env
```
```env
SUPABASE_URL=https://your-project-id.supabase.co
SUPABASE_ANON_KEY=your-supabase-anon-key
SUPABASE_SERVICE_ROLE_KEY=your-supabase-service-role-key

GOOGLE_API_KEY=your-google-ai-studio-api-key
GEMINI_MODEL=gemini-2.5-flash-lite
EMBEDDING_PROVIDER=local
ENABLE_RERANKER=true
```

### Step 4: Build Frontend & Verify Tests
```bash
cd frontend && npm ci && npm run build && npm run lint && cd ..
.venv/bin/pytest
```

### Step 5: Run Application
```bash
.venv/bin/uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
Open [http://localhost:8000](http://localhost:8000) to access DocuMind.

---

## Free Cloud Deployment

DocuMind ships as a multi-stage, non-root Docker image pre-caching both FastEmbed ONNX models (`all-MiniLM-L6-v2` + `ms-marco-MiniLM-L-6-v2`) and serving the React 19 SPA + FastAPI API on port `8000`:

```bash
docker build -t documind:latest .
docker run -p 8000:8000 --env-file .env documind:latest
```

Deploy directly via [`render.yaml`](file:///Users/pranavsaimadala/Documents/new/RAG/render.yaml) (Render free web service with `/health` checks), Hugging Face Spaces (Docker Space), or Fly.io / Koyeb.

---

## License

MIT License — see [LICENSE](LICENSE) for details.
