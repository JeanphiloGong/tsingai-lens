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
                "Submit one or more source-grounded selections from the complete "
                "Objective and PaperExperiment state. Use only response-local "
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
            if (
                isinstance(prior_data, dict)
                and prior_data.get("proposal_digest") == digest
                and prior_data.get("selections") == data["selections"]
            ):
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
