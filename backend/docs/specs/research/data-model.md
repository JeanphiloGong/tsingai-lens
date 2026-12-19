# Research Database Design

This document defines the Research persistence boundary for the module reconstruction. Alembic
migrations own physical schema changes. Runtime repositories use the SQLAlchemy ORM mappings.
Domain objects enforce research invariants. Relational constraints enforce identity, ownership,
uniqueness, and version relationships.

## `research_objectives`

One row represents the current Research Objective aggregate inside a Workspace.

| Column | Type | Nullable | Meaning |
| --- | --- | --- | --- |
| `workspace_id` | varchar(64) | no | Workspace foreign key and composite primary-key column |
| `objective_id` | varchar(128) | no | Stable Objective identity and composite primary-key column |
| `rank` | integer | no | Current rank, positive |
| `origin` | varchar(32) | no | `system_discovered` or `chat_assisted` |
| `created_by_tool_call_id` | varchar(128) | yes | Unique Agent creation call for chat-assisted candidates |
| `payload` | JSON/JSONB | no | Question, scope, provenance, confirmation, and analysis-version fields |
| `created_at`, `updated_at` | timestamptz | no | Aggregate timestamps |

The table has a Workspace foreign key and a unique constraint on
`created_by_tool_call_id`. The payload contains the domain fields below.

```text
question
material_scope
variables
outcomes
mechanisms
constraints
requested_comparator
seed_document_ids
excluded_document_ids
source_relationship_ids
confidence
reason
parent_objective_id
parent_analysis_version
derivation_basis
confirmation_status
active_analysis_version
published_analysis_version
origin
created_by_user_id
created_by_tool_call_id
```

`seed_document_ids` and `excluded_document_ids` cannot overlap. Parent Objective,
parent-analysis-version, and derivation-basis fields must be supplied consistently. A published
version cannot be newer than the active version. The `ResearchObjective` domain model repeats
these checks before persistence.

## `objective_analyses`

One row represents one versioned analysis of one Objective.

| Column | Type | Nullable | Meaning |
| --- | --- | --- | --- |
| `workspace_id`, `objective_id`, `analysis_version` | composite key | no | Objective analysis identity |
| `status` | varchar(16) | no | `queued`, `running`, `succeeded` or `failed` |
| `payload` | JSON/JSONB | no | Fixed Document inputs, preparation fingerprints, progress, contributions, and errors |
| `created_at`, `updated_at` | timestamptz | no | Version timestamps |

A composite foreign key ensures that the analysis belongs to the same Workspace and Objective.
ObjectiveAnalysis records the scientific analysis version. Agent Tasks record
runtime execution and recovery under the owning Work Item.

`research-work-item.v2` stores the Objective snapshot, prepared document
inputs and source versions in the existing JSONB payload. Selection acceptance
freezes `selection_task_id`, `selection_revision`, `revision_ids`,
`selection_ids` and coverage with its observations. An explicit empty
`selection_ids` is valid with that receipt. Synthesis stores `finding_task_id`,
`disposition`, `reasons` and `gaps`. A completed abstention uses `succeeded`
with `phase=abstained` and a paired `abstention_reason` and `abstention_note`.
Only `phase=published` moves `published_analysis_version`. Historical results
remain fixed. See the [result projection](objective-api.md).

## `objective_legacy_archive`

Revision `20261207_0117` snapshots the rows for Objectives, analyses, old
checkpoints, Finding curation and Feedback, plans, Objective Work Items and
retired evidence revisions before rewriting any of them. `id` is the primary
key. `(workspace_id, objective_id, record_kind, record_key)` identifies a
single source row. `source_table`, `source_migration_revision`,
`archive_reason` and `archived_at` identify the capture. `record_payload`
contains the original full row with UTC timestamps. `payload_digest` covers
sorted compact UTF-8 JSON using SHA-256. A conflicting identity aborts the
transaction. An archive fallback rechecks the digest and nested identities.

The archive has a Workspace foreign key with cascading deletion. It survives
candidate replacement. Administrators retain the independent, access-controlled
pre-cutover dump for complete recovery. A database that already passed an
older destructive `0117` needs that dump to recover the missing records.

## Research relationships

- `objective_experiment_selection` binds an Objective analysis version to a PaperExperiment
  revision.
- `selection_measurement` binds a selection to a concrete measurement result.
- Findings, Source-backed observations, and comparison groups reference fixed
  Objective analysis versions and Source identities. Follow-up Plan revisions
  are deferred and are not part of the current Research graph.
- Document and Source versions remain owned by Document. Research stores the identity, version,
  and digest needed to verify the reference.

## Naming migration

Some historical migrations still use `collection_id`, while the target ORM and API use
`workspace_id`. Before adding new Research migrations, inventory every old foreign key, index,
Repository query, and JSON key. The migration chain must rename these references explicitly and
provide a tested downgrade or a documented irreversible boundary. Renaming the ORM attribute alone
does not change the deployed database.

## ORM ownership

The current mapped classes live in `backend/infra/persistence/postgres/models/objective.py`.
The current module-first layout places Research repositories under `backend/research/repositories/`
while keeping persistence mappings under the shared infrastructure boundary. Research repositories
return domain objects or named projections to application services. ORM records do not become HTTP
responses.
