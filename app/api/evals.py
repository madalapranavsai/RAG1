import sys
import json
import asyncio
from pathlib import Path
from typing import Dict, Any, List, Optional
from fastapi import APIRouter, HTTPException, BackgroundTasks, Depends, Query
from fastapi.concurrency import run_in_threadpool

from app.api.auth import get_current_user
from app.core.limits import eval_rate_limiter
from app.core.supabase import get_admin_client

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from evals.run_eval import run_evaluation, DEFAULT_DATASET, REPORTS_DIR
except ImportError:
    run_evaluation = None
    DEFAULT_DATASET = PROJECT_ROOT / "evals" / "benchmark_dataset.json"
    REPORTS_DIR = PROJECT_ROOT / "evals" / "reports"

router = APIRouter(prefix="/api/evals", tags=["evals"])

eval_running = False
last_eval_error: Optional[str] = None
_eval_lock = asyncio.Lock()


def _load_latest_from_db_sync() -> Optional[Dict[str, Any]]:
    """Best-effort read of the latest persisted eval report from Supabase eval_runs."""
    try:
        supabase = get_admin_client()
        resp = (
            supabase.table("eval_runs")
            .select("report")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        rows = resp.data if isinstance(resp.data, list) else []
        if rows and isinstance(rows[0], dict) and isinstance(rows[0].get("report"), dict):
            return rows[0]["report"]
    except Exception:
        return None
    return None


def _load_history_from_db_sync(limit: int = 10) -> List[Dict[str, Any]]:
    try:
        supabase = get_admin_client()
        resp = (
            supabase.table("eval_runs")
            .select("id, mode, sample_count, passed, composite_score, metrics, created_at")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        rows = resp.data if isinstance(resp.data, list) else []
        return [r for r in rows if isinstance(r, dict)]
    except Exception:
        return []


def _persist_latest_report_to_db_sync(triggered_by: Optional[str] = None) -> None:
    report_file = REPORTS_DIR / "latest_eval.json"
    if not report_file.exists():
        return
    try:
        with open(report_file, "r", encoding="utf-8") as f:
            report = json.load(f)
        metrics = report.get("metrics") or {}
        supabase = get_admin_client()
        supabase.table("eval_runs").insert(
            {
                "triggered_by": triggered_by,
                "mode": str(report.get("mode", "e2e")),
                "sample_count": int(report.get("sample_count", 0) or 0),
                "passed": bool(report.get("passed", False)),
                "composite_score": float(metrics.get("composite_score", 0.0) or 0.0),
                "metrics": metrics,
                "report": report,
            }
        ).execute()
    except Exception:
        # Table may not be migrated yet; local latest_eval.json remains source of truth
        pass


@router.get("/latest")
async def get_latest_eval(user: Dict[str, Any] = Depends(get_current_user)):
    """Returns the most recent RAG Triad evaluation metrics (Supabase eval_runs with local JSON fallback)."""
    db_report = await run_in_threadpool(_load_latest_from_db_sync)
    if db_report:
        return db_report

    report_file = REPORTS_DIR / "latest_eval.json"
    if not report_file.exists():
        return {
            "timestamp": "No runs yet",
            "sample_count": 0,
            "fail_under_threshold": 0.75,
            "passed": False,
            "metrics": {
                "composite_score": 0.0,
                "avg_faithfulness": 0.0,
                "avg_answer_relevance": 0.0,
                "avg_context_relevance": 0.0,
                "avg_fact_recall": 0.0,
                "crag_accuracy": 0.0,
                "avg_latency_ms": 0.0,
            },
            "results": [],
        }

    try:
        with open(report_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read evaluation report: {str(e)}")


@router.get("/history")
async def get_eval_history(
    limit: int = Query(default=10, ge=1, le=50),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Returns recent persisted evaluation runs for trend monitoring."""
    runs = await run_in_threadpool(_load_history_from_db_sync, limit)
    return {"runs": runs}


async def _run_eval_background(sample_size: int = 5, triggered_by: Optional[str] = None):
    global eval_running, last_eval_error
    try:
        last_eval_error = None
        if run_evaluation:
            await run_evaluation(DEFAULT_DATASET, sample_size=sample_size, fail_under=0.75)
            await run_in_threadpool(_persist_latest_report_to_db_sync, triggered_by)
    except Exception as e:
        last_eval_error = str(e)
    finally:
        eval_running = False


@router.post("/trigger")
async def trigger_eval(
    background_tasks: BackgroundTasks,
    sample_size: int = Query(default=5, ge=1, le=25),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Triggers an authenticated, rate-limited evaluation run in the background."""
    global eval_running
    if run_evaluation is None:
        raise HTTPException(status_code=503, detail="Evaluation runner is unavailable in this environment.")

    eval_rate_limiter.check(f"eval:{user['id']}")

    async with _eval_lock:
        if eval_running:
            return {"status": "already_running", "message": "Evaluation is already executing"}
        eval_running = True

    background_tasks.add_task(_run_eval_background, sample_size, str(user["id"]))
    return {"status": "started", "message": f"Triggered evaluation benchmark on {sample_size} cases"}


@router.get("/status")
async def get_eval_status(user: Dict[str, Any] = Depends(get_current_user)):
    return {"is_running": eval_running, "last_error": last_eval_error}
