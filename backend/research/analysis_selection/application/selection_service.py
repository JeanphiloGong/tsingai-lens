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
