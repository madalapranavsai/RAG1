# Agent Guidelines for DocuMind

## Technology Stack
- **Language**: Python 3.12+ (Backend) & TypeScript / React 19 (Frontend)
- **Backend & Web Framework**: FastAPI with async-safe threadpool offloading, SSE streaming, and SPA static serving
- **Frontend**: React 19, Vite, Tailwind CSS v4 (Swiss & Archival Editorial Design System)
- **RAG Framework**: LangGraph (`StateGraph`) Corrective RAG + LangChain Core
- **LLM**: Google Gemini (`gemini-2.5-flash-lite`) via `langchain-google-genai`
- **Embeddings & Reranking**: FastEmbed (`sentence-transformers/all-MiniLM-L6-v2` 384d + `Xenova/ms-marco-MiniLM-L-6-v2` ONNX cross-encoder)
- **Database & Vector Store**: Supabase PostgreSQL with `pgvector` (HNSW cosine + `tsvector` GIN hybrid RRF search)
- **Testing & CI**: `pytest` (`tests/`), `tsc -b && vite build`, `oxlint`, GitHub Actions (`.github/workflows/ci.yml`)
- **Deployment**: Multi-stage Docker (`Dockerfile`), Render (`render.yaml`), Hugging Face Spaces

## Coding Conventions
1. Always use the project virtual environment `.venv/bin/python` and `.venv/bin/pip`.
2. Follow PEP 8 and use type annotations throughout the codebase.
3. Keep all database queries strictly tenant-isolated by filtering by `workspace_id` and verifying workspace membership.
4. Never expose secret keys (such as `SUPABASE_SERVICE_ROLE_KEY` or `GOOGLE_API_KEY`) to client-side code or templates.
5. Keep blocking Supabase/FastEmbed/LangGraph calls off the FastAPI async event loop via `run_in_threadpool`.
6. Run `.venv/bin/pytest` and `cd frontend && npm run build && npm run lint` after making changes.
