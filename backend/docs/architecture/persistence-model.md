# Persistence Model

## Current ownership

The database keeps current Workspace membership, one preparation aggregate per
Document, Work Item execution state, and immutable research revisions.

    Workspace
      -> Document
         -> DocumentPreparation
            -> Source artifact
            -> DocumentProfile
            -> Paper Map

    WorkspaceAnalysis Work Item
      -> Discovery Agent Task
      -> Candidate Objective
      -> ObjectiveResearch Work Item
         -> Agent Tasks
         -> PaperExperiment revisions
         -> ObjectiveExperimentSelection
         -> ComparisonGroup
         -> Finding

The real preparation state is document_preparations. It is keyed by
document_id and stores the current Source/Profile/Paper Map sections together
with status, current_stage, progress, warnings, errors, input fingerprint,
completed preparation fingerprint, and attempt timestamps. The documents table
keeps uploaded-file identity and storage metadata. It does not own the
preparation lifecycle.

## Document preparation

POST /workspaces/{workspace_id}/documents/{document_id}/preparation verifies
ownership, creates or reuses the row, and starts an in-process asyncio task.
The task updates the same row as it parses Source, extracts references, builds
the Profile, and reaches ready. A retry starts a new attempt after checking
the current file and model fingerprints. There is no preparation run table,
worker claim, lease, or external queue.

Source and Profile repositories write their sections in the same
document_preparations aggregate. A Source-only update cannot relabel a
Profile, and a Profile update cannot relabel the Source fingerprint. Paper Map
is a lazy Research discovery artifact that is reused only when its input
fingerprint still matches the preparation row.

## Research execution

A Research Work Item owns the user-visible scope and revision. Each model
execution is an Agent Task associated with that Work Item. Task checkpoints and
operations belong to Agent Task persistence. Research application code validates
the completed checkpoint and atomically writes PaperExperiment, Selection,
ComparisonGroup, and Finding revisions plus Work Item revision links.

Work Item status and current stage describe research progress. Model retries,
JSON repair, token limits, and provider failures remain Agent runtime outcomes
and do not create scientific records.

## Historical migrations

Earlier Alembic revisions contain retired tables and data transformations.
They remain in the migration chain so existing databases can upgrade safely.
The current head drops the retired pipeline_runs table. No current ORM,
repository, route, worker, or browser client reads that table.
