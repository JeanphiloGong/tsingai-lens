# TsingAI-Lens Backend

FastAPI backend for document ingestion, document-level research preparation,
selected-paper Objective discovery, PaperExperiment reconstruction, and
comparison-backed research results.

## Current Research Flow

```text
Workspace
  -> current Documents

Document
  -> SourceDocument
  -> DocumentProfile

selected ready Documents
  -> lightweight PaperMap (lazy, for discovery navigation)
  -> Objective candidates

prepared Source + complete reads
  -> Source-grounded PaperExperiment revisions

confirmed Objective + selected ready Documents
  -> reuse or create PaperExperiment revisions
  -> ObjectiveExperimentSelection
  -> optional cross-paper ComparisonGroup
  -> Finding
```

A Workspace groups papers. It does not own a generated snapshot. Each Document
owns its current preparation status and current Source and Profile. A Paper Map
is a lazy, document-scoped navigation artifact built by Objective discovery or
analysis for the explicitly selected ready Documents. Adding or retrying one
paper never rebuilds unrelated papers or maps.
Objective analysis selects fixed PaperExperiment revisions, reusing suitable
stored facts or extracting and persisting new revisions as needed. It does not
reuse a runtime per-document Evidence checkpoint. A later supplement creates a successor
revision while earlier Findings keep their original selection references.

The Research Agent can also author one or more paper-local experiments directly
after reading complete Sources. It first proposes a review-only Draft, then an
approved write creates immutable revisions through the canonical writer. This
paper-fact path does not require or publish an Objective analysis and does not
create a Selection or Finding automatically. A later Objective analysis can
reuse revisions from one or more papers.

## Ownership Map

- `http_api/`: Shared HTTP authentication, response envelopes, and exception handling.
- `document/`: Document lifecycle, upload, preparation, profiles, Source reads, and document routes.
- `workspace/`: Workspace application services, routes, domain objects, and persistence.
- `research/`: Objective discovery, PaperExperiment extraction, selection, and Finding synthesis.
- `conversation/`: Workspace-owned conversation paths, forks, answer ratings, and
  the user-facing Conversation Agent composition.
- `agent_core/`: Generic Task execution, checkpoints, tools protocol, approvals,
  and ModelCall audit.
- `agent_training_data/`: Training trace, annotation, SFT candidate, export,
  and training-data HTTP routes.
- `model_connections/`: Provider connection configuration, assignment,
  administration, and connectivity checks.
- `conversation/agent/`: Conversation Agent Registry, prompt profile, and task API.
- `research/agent/`: Research Agent Registry, prompt profile, and research capabilities.
- `document/application/preparation_runner.py`: Direct document preparation execution and state transitions.
- `*/domain/`: Module-owned business objects, invariants, and state transitions.
- `*/repositories/`: Module-owned PostgreSQL queries, mappings, and dedicated
  query results. Model connection persistence lives under
  `model_connections/repositories/`.
- `infra/`: database connections, ORM tables, transactions, object storage,
  Source parsing, and model clients.
- `docs/`: Backend architecture, API, and operations authorities.

## Public HTTP Contract

- Business APIs: `/api/v1/*`
- OpenAPI: `/api/openapi.json`
- Swagger UI: `/api/docs`
- ReDoc: `/api/redoc`

The main preparation and research commands are:

```text
POST /api/v1/workspaces/{workspace_id}/documents
POST /api/v1/workspaces/{workspace_id}/documents/{document_id}/preparation
POST /api/v1/workspaces/{workspace_id}/objective-discovery
POST /api/v1/workspaces/{workspace_id}/objectives/{objective_id}/analysis
```

Objective discovery and analysis both require an explicit non-empty
`document_ids` selection. Every selected Document must be ready.

## Formal Backend Docs

- [`docs/README.md`](docs/README.md): backend reading order.
- [`docs/specs/api.md`](docs/specs/api.md): public API contract.
- [`docs/specs/conversation-agent/README.md`](docs/specs/conversation-agent/README.md):
  Conversation and Agent API, tree, Feedback, and persistence contracts.
- Model connections: [HTTP API](docs/specs/model-connections/api.md) and
  [data model](docs/specs/model-connections/data-model.md).
- [`docs/architecture/overview.md`](docs/architecture/overview.md): ownership and
  runtime flow.
- [`docs/architecture/persistence-model.md`](docs/architecture/persistence-model.md):
  current identities and storage rules.
- [`docs/architecture/database.md`](docs/architecture/database.md): schema
  catalog grouped by logic flow and module ownership.
- [`docs/runbooks/backend-ops.md`](docs/runbooks/backend-ops.md): local operation.

## Local Development

```bash
cd backend
uv venv .venv && source .venv/bin/activate
uv sync

# Export USER_RPC_TARGET/CA/CERT/KEY as described in ../user-service/README.md.
# Set LENS_MODEL_KEY_FILE to the absolute path of your 32-byte master key.
# Use a fresh database here. Existing databases require the documented cutovers.
export LLM_BASE_URL=http://localhost:11434/v1
export LLM_MODEL=qwen1.5-8b-chat
export LLM_API_KEY=sk-local
export CORE_EXTRACTION_MAX_CONCURRENCY=4
export LENS_DATABASE_URL='postgresql+psycopg://lens:<password>@localhost:5432/lens-postgres-dev'

alembic upgrade head
alembic current --check-heads
uvicorn main:app --reload --port 8010
```

PostgreSQL is the maintained structured-state authority. Alembic is the only
schema authority. Do not add a runtime schema fallback or compatibility read.
See [model credential operations](docs/runbooks/model-key-operations.md) for
master-key setup and the migration of existing provider keys. Existing Chat
databases can follow the [retirement procedure](docs/runbooks/chat-retirement.md)
before upgrading to head.

Research task execution requires the three independent workers documented in
[`scripts/README.md`](scripts/README.md#research-workers). HTTP requests only
queue work; Web startup does not resume or interrupt worker executions.
