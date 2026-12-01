import asyncio
import json

from agent_core.application.model import ModelTurn

from agent_training_data.sft.annotation import TaskAnnotation, decide
from agent_training_data.sft.model import annotate


def test_decision_uses_feedback_and_confidence_without_quality_score():
    annotation = TaskAnnotation(
        satisfaction="unknown",
        task_family="research_synthesis",
        task_tags=("uses_tools",),
        confidence=0.9,
        evidence_refs=("answer",),
        reason="Evidence was supplied.",
    )
    assert decide(exclusions=[], annotation=annotation, feedback=()).status == "eligible"
    assert decide(
        exclusions=[], annotation=annotation, feedback=({"rating": "not_helpful"},)
    ).status == "review_required"


def test_model_output_is_validated():
    async def run() -> None:
        async def call(_system: str, _user: str) -> ModelTurn:
            return ModelTurn(
                content=json.dumps(
                    {
                        "satisfaction": "positive",
                        "task_family": "research_synthesis",
                        "task_tags": ["uses_tools"],
                        "confidence": 0.9,
                        "evidence_refs": ["answer"],
                        "reason": "Grounded answer.",
                    }
                )
            )

        result = await annotate(call, system_prompt="system", user_prompt="input")
        assert result.satisfaction == "positive"
        assert result.task_tags == ("uses_tools",)

    asyncio.run(run())
