"""Research Agent capability for proposing Finding synthesis."""

from __future__ import annotations

from agent_core.repositories.agent_task_repository import AgentTaskRepository
from agent_core.tools.registry import ToolExecutionContext, ToolSpec
from agent_core.domain.chat import ChatResourceRef, ChatToolResult, ToolResultStatus
from research.application.results.finding_synthesis_proposal_contract import (
    FindingSynthesisArguments,
    finding_synthesis_data,
)


_task_repository = AgentTaskRepository()


class ProposeFindingSynthesisCapability:
    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="propose_finding_synthesis",
            description=(
                "With no selections, submit syntheses=[], disposition and reasons. Use "
                "coverage_incomplete for missing material, otherwise insufficient_evidence "
                "with gaps grounded in reviewed documents. For selected evidence, "
                "synthesize one Finding for each supported comparison dimension. "
                "Use only response-local selection keys from the provided state. "
                "Do not repeat factors, outcomes, directions or formal IDs. "
                "Explain the conclusion and preserve attribution limits."
            ),
            handler=self.execute,
            input_model=FindingSynthesisArguments,
        )

    async def execute(
        self,
        context: ToolExecutionContext,
        arguments: FindingSynthesisArguments,
    ) -> ChatToolResult:
        data = finding_synthesis_data(arguments)
        prior_results = await _task_repository.read_successful_results(
            task_id=context.task_id,
            user_id=context.user_id,
            names=("propose_finding_synthesis",),
        )
        for _name, result in reversed(prior_results):
            prior_data = result.get("data")
            if prior_data == data:
                return ChatToolResult(
                    tool_call_id=context.tool_call_id,
                    status=ToolResultStatus.SUCCEEDED,
                    data=prior_data,
                    resource_refs=(
                        ChatResourceRef(
                            resource_type="finding_synthesis_proposal",
                            resource_id=f"{context.task_id}:{data['proposal_digest'][:24]}",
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
                    resource_type="finding_synthesis_proposal",
                    resource_id=f"{context.task_id}:{data['proposal_digest'][:24]}",
                    href=None,
                ),
            ),
        )


__all__ = ["ProposeFindingSynthesisCapability"]
