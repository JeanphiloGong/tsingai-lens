"""Apply model annotation and deterministic SFT routing to one Candidate."""

from __future__ import annotations

from agent_training_data.sft.annotation import decide
from agent_training_data.sft.model import AnnotationCall, annotate
from agent_training_data.sft.prompts import ANNOTATION_SYSTEM_PROMPT, build_annotation_prompt
from agent_training_data.repositories.training_data_annotation_repository import (
    training_data_annotation_repository,
)
from agent_training_data.repositories.training_data_candidate_repository import training_data_candidate_repository


async def process_annotation_job(db, *, job, model_call: AnnotationCall) -> None:
    await annotate_candidate(
        db,
        task_id=job.task_id,
        output_id=job.output_id,
        model_call=model_call,
    )


async def annotate_candidate(db, *, task_id: str, output_id: str, model_call: AnnotationCall) -> None:
    candidate = await training_data_candidate_repository.read_current(
        db, task_id=task_id, output_id=output_id
    )
    if candidate is None:
        raise LookupError(output_id)
    feedback = tuple(candidate.feedback or ())
    annotation = await annotate(
        model_call,
        system_prompt=ANNOTATION_SYSTEM_PROMPT,
        user_prompt=build_annotation_prompt(candidate.normalized_payload, feedback),
    )
    decision = decide(
        exclusions=list(candidate.exclusions or ()),
        annotation=annotation,
        feedback=feedback,
    )
    await training_data_annotation_repository.save(
        db,
        candidate_id=candidate.candidate_id,
        processing_revision=candidate.processing_revision,
        annotation=annotation,
        decision=decision,
    )
