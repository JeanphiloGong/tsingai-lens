"""Real repository claims and short transactions for scientific persistence fixtures."""

from document.repositories.profile_repository import ProfileRepo
from workspace.application import workspace_service
from document.domain.profile import DocumentProfile


async def claim_analysis_fixture(
    repository, workspace_id, objective_id, analysis_version
):
    job = await repository.claim_next_objective_analysis_job(
        worker_id="scientific-fixture", lease_duration=timedelta(seconds=300)
    )
    if job is None:
        return None
    assert job.analysis.key == (workspace_id, objective_id, analysis_version)
    for item in job.analysis.document_inputs:
        await ProfileRepo.replace(
            workspace_id,
            DocumentProfile(
                document_id=item.document_id,
                description=item.document_id,
                doc_type="experimental",
                source_fingerprint=item.preparation_fingerprint,
                profile_fingerprint=item.preparation_fingerprint,
                profile_version="document_profile.v2",
                generated_at="2026-01-01T00:00:00Z",
            ),
        )
        await workspace_service.update_document_preparation(
            workspace_id, item.document_id, status="ready"
        )
    if not hasattr(repository, "_fixture_jobs"):
        repository._fixture_jobs = {}
    repository._fixture_jobs[job.analysis.key] = job
    return job.analysis


def analysis_job_fixture(repository, workspace_id, objective_id, analysis_version):
    return repository._fixture_jobs[(workspace_id, objective_id, analysis_version)]
