"""Research Agent capability for proposing Objective experiment selections."""

from __future__ import annotations

from agent_core.repositories.agent_task_repository import AgentTaskRepository
from agent_core.tools.registry import ToolExecutionContext, ToolSpec
from agent_core.domain.chat import ChatResourceRef, ChatToolResult, ToolResultStatus
from research.application.results.selection_proposal_contract import (
    SelectionProposalArguments,
    selection_proposal_data,
)


_task_repository = AgentTaskRepository()


class ProposeObjectiveSelectionCapability:
    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="propose_objective_selection",
            description=(
                "Submit coverage for each document, including the reason, and zero or more "
                "selections. For a document with screening=null, cite each observation "
                "by experiment_key and measurement_key and copy its exact result_text. "
                "Only screening.sources keys can supply source_label for excerpt observations. "
                "Use only response-local "
                "experiment, measurement and comparison keys. Explain why each "
                "selection answers the Objective and record missing context or "
                "limitations. Do not submit formal IDs. This creates a recoverable "
                "proposal and does not create ObjectiveExperimentSelection."
            ),
            handler=self.execute,
            input_model=SelectionProposalArguments,
        )

    async def execute(
        self,
        context: ToolExecutionContext,
        arguments: SelectionProposalArguments,
    ) -> ChatToolResult:
        data = selection_proposal_data(arguments)
        prior_results = await _task_repository.read_successful_results(
            task_id=context.task_id,
            user_id=context.user_id,
            names=("propose_objective_selection",),
        )
        digest = data["proposal_digest"]
        for _name, result in reversed(prior_results):
            prior_data = result.get("data")
            if prior_data == data:
                return ChatToolResult(
                    tool_call_id=context.tool_call_id,
                    status=ToolResultStatus.SUCCEEDED,
                    data=prior_data,
                    resource_refs=(
                        ChatResourceRef(
                            resource_type="selection_proposal",
                            resource_id=f"{context.task_id}:{digest[:24]}",
                            href=None,
                        ),
                    ),
                )
        return ChatToolResult(
            tool_call_id=context.tool_call_id,
            status=ToolResultStatus.SUCCEEDED,
            data=data,
            resource_refs=(
                ChatResourceRef(
                    resource_type="selection_proposal",
                    resource_id=f"{context.task_id}:{digest[:24]}",
                    href=None,
                ),
            ),
        )


__all__ = ["ProposeObjectiveSelectionCapability"]
