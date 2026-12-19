from typing import Annotated
from datetime import datetime
import json

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from research.agent.runtime import research_task_execution
from http_api.authentication import get_current_user_id
from conversation.application.conversation_service import conversation_service
from agent_core.repositories.agent_task_repository import TaskNotFound
from exceptions import (
    RequestInvalidException,
    ResourceConflictException,
    ResourceNotFoundException,
)
from research.discovery.repositories.discovery_repository import DiscoveryRepository
from research.application.paper_experiment_service import PaperExperimentService
from research.application.results.selection_materialization_service import (
    SelectionMaterializationService,
)
from research.application.results.finding_synthesis_materialization_service import (
    FindingSynthesisMaterializationService,
)
from research.application.task_execution_service import ResearchTaskExecution
from research.repositories.objective_experiment_selection_repository import (
    ObjectiveExperimentSelectionRepository,
)
from research.repositories.comparison_group_repository import ComparisonGroupRepository
from research.repositories.experiment_finding_repository import (
    ExperimentFindingRepository,
)
from research.repositories.paper_experiment_repository import PaperExperimentRepository
from research.repositories.work_item_repository import WorkItemRepository
from http_api.response import ApiResponse, make_api_response

router = APIRouter(tags=["research-work-items"])
work_items = WorkItemRepository()
discovery = DiscoveryRepository()
paper_experiments = PaperExperimentService(work_items)
selection_materializer = SelectionMaterializationService(
    work_items=work_items,
    selections=ObjectiveExperimentSelectionRepository(),
    paper_experiments=PaperExperimentRepository(),
)
finding_materializer = FindingSynthesisMaterializationService(
    work_items=work_items,
    selections=ObjectiveExperimentSelectionRepository(),
    paper_experiments=PaperExperimentRepository(),
    groups=ComparisonGroupRepository(),
    findings=ExperimentFindingRepository(),
)


async def accept_research_task_output(context, user_id: str) -> None:
    if context.action == "select_objective_experiments":
        await selection_materializer.materialize(context=context, user_id=user_id)
        return
    if context.action == "synthesize_findings":
        await finding_materializer.materialize(context=context, user_id=user_id)
        return
    if context.action == "reconstruct_experiments":
        await paper_experiments.accept_task_output(context, user_id)
        return
    raise RequestInvalidException(data={"code": "research_stage_invalid"})


research_execution = ResearchTaskExecution(
    agent_execution=research_task_execution,
    agent_tasks=research_task_execution.repository,
    accept_task_output=accept_research_task_output,
)
UserId = Annotated[str, Depends(get_current_user_id)]


class IntakeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]
    document_ids: list[str] = Field(default_factory=list)


class ResearchTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    retry_task_id: str | None = Field(default=None, min_length=1, max_length=128)
    revalidate_task_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def one_action(self):
        if self.revalidate_task_id and self.retry_task_id:
            raise ValueError("Choose one stage action")
        return self


class ScopeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    work_item_id: str
    workspace_id: str
    title: str
    kind: str
    current_stage: str
    document_ids: list[str]


class WorkItemDetailResponse(ScopeResponse):
    status: str
    timeline_id: str | None
    objective_id: str | None
    parent_work_item_id: str | None
    input_revision_ids: list[str]
    output_revision_ids: list[str]
    task_ids: list[str]
    requires_user_confirmation: bool
    blocked_reason: str | None
    revision: int


class TimelineMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)
    ]
    parent_message_id: str | None = Field(default=None, min_length=1, max_length=128)


class TimelineMessageResponse(BaseModel):
    message_id: str
    parent_message_id: str | None
    role: str
    content: str
    created_at: datetime


class WorkItemTimelineResponse(BaseModel):
    timeline_id: str
    work_item_id: str
    messages: list[TimelineMessageResponse]
    task_ids: list[str]


class DiscoveryObjectiveResponse(BaseModel):
    objective_id: str
    question: str
    source_relationship_ids: list[str]
    child_work_item_id: str
    child_stage: str


class DiscoveryResultResponse(BaseModel):
    work_item_id: str
    revision: int
    status: str
    current_stage: str
    objectives: list[DiscoveryObjectiveResponse]


@router.post(
    "/workspaces/{workspace_id}/research-work-items",
    response_model=ApiResponse[ScopeResponse],
)
async def accept_scope(workspace_id: str, request: IntakeRequest, user_id: UserId):
    scope = await work_items.accept(
        workspace_id=workspace_id,
        user_id=user_id,
        title=request.title,
        document_ids=request.document_ids,
    )
    return make_api_response(data=ScopeResponse.model_validate(scope))


@router.get(
    "/research-work-items/{work_item_id}",
    response_model=ApiResponse[WorkItemDetailResponse],
)
async def reopen_scope(work_item_id: str, user_id: UserId):
    detail = await work_items.read_detail(work_item_id=work_item_id, user_id=user_id)
    return make_api_response(data=WorkItemDetailResponse.model_validate(detail))


@router.get(
    "/research-work-items/{work_item_id}/timeline",
    response_model=ApiResponse[WorkItemTimelineResponse],
)
async def read_timeline(work_item_id: str, user_id: UserId):
    timeline = await work_items.get_or_create_timeline(
        work_item_id=work_item_id,
        user_id=user_id,
    )
    messages = await work_items.read_timeline_messages(
        work_item_id=work_item_id,
        user_id=user_id,
    )
    detail = await work_items.read_detail(work_item_id=work_item_id, user_id=user_id)
    return make_api_response(
        data=WorkItemTimelineResponse(
            timeline_id=timeline.conversation_id,
            work_item_id=work_item_id,
            messages=[
                TimelineMessageResponse(
                    message_id=item.message_id,
                    parent_message_id=item.parent_message_id,
                    role=item.role,
                    content=item.content,
                    created_at=item.created_at,
                )
                for item in messages
            ],
            task_ids=list(detail.task_ids),
        )
    )


@router.get(
    "/research-work-items/{work_item_id}/discovery",
    response_model=ApiResponse[DiscoveryResultResponse],
)
async def read_discovery(work_item_id: str, user_id: UserId):
    result = await discovery.read_discovery_results(
        work_item_id=work_item_id,
        user_id=user_id,
    )
    return make_api_response(
        data=DiscoveryResultResponse(
            work_item_id=result.work_item_id,
            revision=result.revision,
            status=result.status,
            current_stage=result.current_stage,
            objectives=[
                DiscoveryObjectiveResponse(
                    objective_id=item.objective_id,
                    question=item.question,
                    source_relationship_ids=list(item.source_relationship_ids),
                    child_work_item_id=item.child_work_item_id,
                    child_stage=item.child_stage,
                )
                for item in result.objectives
            ],
        )
    )


@router.post(
    "/research-work-items/{work_item_id}/messages",
    response_model=ApiResponse[dict[str, str]],
)
async def send_timeline_message(
    work_item_id: str,
    request: TimelineMessageRequest,
    user_id: UserId,
):
    accepted = await conversation_service.accept_work_item_message(
        work_item_id=work_item_id,
        user_id=user_id,
        parent_message_id=request.parent_message_id,
        content=request.message,
    )
    return make_api_response(
        data={
            "task_id": accepted.task_id,
            "trigger_message_id": accepted.trigger_message_id,
            "status": accepted.status,
        }
    )


@router.post(
    "/research-work-items/{work_item_id}/tasks",
    response_model=ApiResponse[dict[str, str]],
)
async def create_research_task(
    work_item_id: str,
    request: ResearchTaskRequest,
    user_id: UserId,
):
    task_id, status = await research_execution.create_task(
        work_item_id=work_item_id,
        user_id=user_id,
        expected_revision=request.expected_revision,
        retry_task_id=request.retry_task_id,
        revalidate_task_id=request.revalidate_task_id,
    )
    return make_api_response(data={"task_id": task_id, "status": status})


@router.get("/research-work-items/{work_item_id}/tasks/{task_id}/events")
async def work_item_task_events(
    work_item_id: str,
    task_id: str,
    user_id: UserId,
    after_revision: Annotated[int, Query(ge=0)] = 0,
) -> StreamingResponse:
    # Resolve the Task and owner before the first SSE byte commits the HTTP status.
    try:
        await research_task_execution.repository.read_research_task(
            work_item_id=work_item_id,
            task_id=task_id,
            user_id=user_id,
        )
    except TaskNotFound as exc:
        raise ResourceNotFoundException(
            data={"code": "research_work_item_not_found"}
        ) from exc

    def frame(event: dict[str, object]) -> str:
        event_name = str(event["event"])
        return (
            f"event: {event_name}\n"
            f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        )

    async def body():
        sequence = 0

        async def on_completed(context):
            try:
                await research_execution.validate_output(context, user_id)
            except ResourceConflictException as exc:
                if (exc.data or {}).get("code") not in {
                    "prepared_document_input_stale",
                    "research_revision_conflict",
                }:
                    raise
                return
            except RequestInvalidException:
                # The rejected proposal is visible on the Work Item, not a broken SSE connection.
                return

        async for event in research_task_execution.stream_research_task(
            work_item_id=work_item_id,
            task_id=task_id,
            user_id=user_id,
            after_revision=after_revision,
            on_completed=on_completed,
        ):
            sequence += 1
            event = {**event, "sequence": sequence}
            yield frame(event)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
