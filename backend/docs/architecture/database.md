# Database Architecture

## Runtime ownership

- PostgreSQL stores current Workspace, Document, preparation, Conversation,
  Agent Task, Work Item, and research revision state.
- Object storage stores uploaded bytes and extracted figure assets.
- Local preparation output is disposable scratch.
- Alembic is the only schema-change path.

The application creates one SQLAlchemy AsyncEngine during startup and binds
AsyncSessionLocal before serving requests. Repositories open task-local
sessions. Operations that publish several related research records pass one
explicit session through the write path.

## Current tables

| Area | Current authority |
| --- | --- |
| Workspace and uploaded files | workspaces and documents |
| Source, Profile, Paper Map, and preparation progress | document_preparations |
| Conversation timeline and tool history | conversations, messages, and Agent Task tables |
| Research scope and revisions | research_work_items and their revision/task tables |
| Objective and analysis graph | research_objectives, objective_analyses, PaperExperiment, Selection, ComparisonGroup, and Finding tables |

## DocumentPreparation

document_preparations has one row per current Document. It stores the canonical
Source artifact, Profile payload, Paper Map payload, parser metadata, source
fingerprint, and preparation state. Preparation state includes status,
current_stage, progress_percent, progress_detail, errors, warnings,
input_fingerprint, preparation_fingerprint, started_at, and finished_at.

The preparation HTTP command writes processing state and starts an in-process
asyncio task. The task writes each stage result back to this row. Clients read
the same row through the preparation GET endpoint. No preparation worker,
execution queue, lease, or run-history table participates in this flow.

## Research Work Items

A workspace-analysis Work Item freezes its selected document IDs and owns a
timeline. Discovery creates one Agent Task under that Work Item. Each
ObjectiveResearch child Work Item owns its later Agent Tasks. Task checkpoints
are runtime recovery records. Research repositories validate checkpoint output
and write immutable scientific revisions in one transaction.

## Migration policy

Historical migration files may mention retired tables because they describe
older databases. The current migration head removes the old pipeline_runs
table. Current ORM models and repositories do not expose that table.

## Verification

Run focused backend tests from backend:

    .venv/bin/python -m pytest -q tests/unit/document/test_preparation.py tests/unit/services/test_document_preparation_service.py

Run the PostgreSQL persistence suite when DATABASE_URL points to the test
database. The migration test must finish at the current Alembic head and must
show document_preparations as the preparation-state authority.
