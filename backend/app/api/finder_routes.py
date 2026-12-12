"""HTTP endpoints for hardware-fit scoring and GGUF model discovery."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.finder_schemas import (
    FinderInstallJob,
    FinderInstallRequest,
    FinderSearchResponse,
    InstalledFitResponse,
)
from app.services import finder
from app.services.auth import require_auth

router = APIRouter(
    prefix="/api/finder",
    tags=["finder"],
    dependencies=[Depends(require_auth)],
)


@router.get("/installed-fit", response_model=InstalledFitResponse)
async def installed_fit() -> InstalledFitResponse:
    """Rank installed non-embedding models by hardware fit."""
    return await finder.get_installed_model_fit()


@router.get("/search", response_model=FinderSearchResponse)
async def search(
    q: str = "",
    use_case: str = "all",
    limit: int = 15,
) -> FinderSearchResponse:
    """Search downloadable GGUF models and score them against current hardware."""
    return await finder.search_downloadable_models(q, use_case, limit)


@router.post(
    "/install",
    response_model=FinderInstallJob,
    status_code=status.HTTP_202_ACCEPTED,
)
async def install(request: FinderInstallRequest) -> FinderInstallJob:
    """Start a background LM Studio download for a validated model target."""
    return finder.install_job_manager.start_install(request.target)


@router.get("/install/{job_id}", response_model=FinderInstallJob)
async def install_status(job_id: str) -> FinderInstallJob:
    """Return the current state of one background install job."""
    job = finder.install_job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Install job not found")
    return job
