from typing import Annotated
from uuid import UUID

from fastapi import Query, Request

from backend.api.deps import (
    ServicesDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.schemas.jobs import JobListResponse, JobStatus

router = create_workspace_router()


@router.get(
    "/{workspace_id}/jobs",
    response_model=JobListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_workspace_jobs(
    request: Request,
    svc: ServicesDep,
    workspace_id: UUID,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    status: JobStatus | None = None,
    job_type: str | None = None,
    # "Problems only": terminal failures + jobs running past their worker
    # lease (a crashed worker's job, pending the next reclaim sweep) -- the
    # two things D-6 asks this view to surface without a raw status filter.
    problems_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    lease_timeout_seconds = request.app.state.settings.worker_lease_timeout_seconds
    with session_factory() as session:
        return {
            "data": svc.job_read.list_workspace_jobs(
                session=session,
                workspace_id=workspace_id,
                status=status,
                job_type=job_type,
                problems_only=problems_only,
                limit=limit,
                cursor=cursor,
                lease_timeout_seconds=lease_timeout_seconds,
            )
        }
