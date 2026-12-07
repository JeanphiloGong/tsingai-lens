from conversation.agent.runtime import conversation_task_execution
from research.agent.runtime import research_task_execution


def test_conversation_and_research_agents_have_separate_capability_registries():
    conversation_names = {
        spec.name for spec in conversation_task_execution.registry.specs
    }
    research_names = {spec.name for spec in research_task_execution.registry.specs}

    assert "propose_objective_drafts" in conversation_names
    assert "propose_paper_experiment_draft" not in conversation_names
    assert "propose_paper_experiment_draft" in research_names
    assert "create_objective_candidate" not in research_names
    assert conversation_task_execution.profile.name == "conversation_agent"
    assert research_task_execution.profile.name == "research_agent"
    assert conversation_task_execution.operation_projector is None
    assert research_task_execution.operation_projector is not None
