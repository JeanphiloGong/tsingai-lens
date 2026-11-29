from __future__ import annotations

from typing import Any

from application.core.objectives import analysis_service


_PIPELINE_VERSION = "objective-analysis.v2"


async def start_objective_analysis(
    workspace_id: str,
    objective_id: str,
    document_ids: tuple[str, ...],
    *,
    user_id: str,
) -> dict[str, Any]:
    await analysis_service.workspace_service.get_workspace_for_user(workspace_id, user_id)
    return await queue_analysis(workspace_id, objective_id, document_ids)


async def queue_analysis(
    workspace_id: str,
    objective_id: str,
    document_ids: tuple[str, ...],
) -> dict[str, Any]:
    document_inputs = await analysis_service.objective_input_service.resolve_prepared_document_inputs(
        workspace_id,
        document_ids,
    )
    objective, analysis = await analysis_service.ObjectiveRepo.queue_analysis(
        workspace_id,
        objective_id,
        document_inputs=document_inputs,
        pipeline_version=_PIPELINE_VERSION,
        model_name=None,
        prompt_versions={},
    )
    return await analysis_service.build_analysis_result(
        workspace_id,
        objective.objective_id,
        analysis=analysis,
    )


async def get_analysis_state(
    workspace_id: str,
    objective_id: str,
    *,
    user_id: str,
) -> dict[str, Any]:
    await analysis_service.workspace_service.get_workspace_for_user(workspace_id, user_id)
    return await analysis_service.build_analysis_result(workspace_id, objective_id)


async def get_analysis_status(
    workspace_id: str,
    objective_id: str,
    *,
    user_id: str,
) -> dict[str, Any]:
    """Read the active analysis progress needed by the polling clients."""

    await analysis_service.workspace_service.get_workspace_for_user(workspace_id, user_id)
    objective = await analysis_service._require_objective(workspace_id, objective_id)
    analysis = await analysis_service.ObjectiveRepo.read_analysis(
        workspace_id,
        objective.objective_id,
        objective.active_analysis_version,
    )
    if analysis is None:
        return {
            "workspace_id": workspace_id,
            "objective_id": objective.objective_id,
            "analysis_version": None,
            "status": None,
            "phase": None,
            "processed_document_count": 0,
            "total_document_count": 0,
            "current_document_id": None,
            "progress_message": None,
            "error_code": None,
            "error_message": None,
            "created_at": None,
            "started_at": None,
            "completed_at": None,
        }
    return {
        "workspace_id": workspace_id,
        "objective_id": objective.objective_id,
        "analysis_version": analysis.analysis_version,
        "status": analysis.status,
        "phase": analysis.phase,
        "processed_document_count": analysis.processed_document_count,
        "total_document_count": analysis.total_document_count,
        "current_document_id": analysis.current_document_id,
        "progress_message": analysis.progress_message,
        "error_code": analysis.error_code,
        "error_message": (
            analysis_service.analysis_error_message(analysis.error_code)
            if analysis.status == "failed"
            else analysis.error_message
        ),
        "created_at": analysis.created_at.isoformat() if analysis.created_at else None,
        "started_at": analysis.started_at.isoformat() if analysis.started_at else None,
        "completed_at": (
            analysis.completed_at.isoformat() if analysis.completed_at else None
        ),
    }
