"""
NIRIKSHAK AI — Analysis Orchestration Router (Phase 4)

Endpoints:
- POST /api/analysis/run: Execute feature engineering, Isolation Forest anomaly scoring, and risk ranking.
- GET /api/analysis/status: Retrieve current analysis status and summary metrics.
"""

from threading import BoundedSemaphore
from typing import Annotated

from app.ml.analyzer import (
    AnalysisStatusResponse,
    AnalysisSummary,
    get_analysis_status,
    run_full_analysis,
)
from app.pipeline.storage import has_normalized_data
from app.routers.datasets import active_dataset_data_source
from app.security.audit import append_event
from app.security.auth import Principal, require_roles
from app.security.rate_limit import consume_rate_limit
from fastapi import APIRouter, Depends, HTTPException, Request, status

router = APIRouter()
_ANALYSIS_SLOTS = BoundedSemaphore(1)


@router.post("/run", response_model=AnalysisSummary, status_code=status.HTTP_200_OK)
def run_analysis(
    request: Request,
    principal: Annotated[Principal, Depends(require_roles("analyst", "admin"))],
):
    """
    Trigger end-to-end ML feature extraction, Isolation Forest outlier scoring,
    and multi-dimensional risk prioritization over the uploaded dataset.
    """
    if not has_normalized_data():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No normalized dataset available. Please upload a valid dataset before running analysis.",
        )

    consume_rate_limit(
        "analysis.run",
        principal,
        request.client.host if request.client else None,
        limit=3,
        window_seconds=60,
    )
    if not _ANALYSIS_SLOTS.acquire(blocking=False):
        raise HTTPException(
            status_code=429,
            detail="An analysis is already running",
            headers={"Retry-After": "5"},
        )
    try:
        append_event("analysis.run_started", actor_id=principal.user_id)
        summary = run_full_analysis(data_source=active_dataset_data_source())
        append_event("analysis.run_completed", actor_id=principal.user_id)
        return summary
    except Exception as err:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error",
        ) from err
    finally:
        _ANALYSIS_SLOTS.release()


@router.get(
    "/status", response_model=AnalysisStatusResponse, status_code=status.HTTP_200_OK
)
def get_status():
    """
    Retrieve current ML analysis readiness and summary metrics.
    """
    return get_analysis_status()
