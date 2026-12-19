# Research Work Item Data Model

Alembic migrations own physical schema changes. Runtime repositories use
SQLAlchemy ORM mappings. Work Item tables keep workflow state and lineage
identities. They do not copy Research result payloads or Agent runtime data.

## `research_work_items`

| Column | Type | Nullable | Meaning |
| --- | --- | --- | --- |
| `work_item_id` | varchar(64) | no | Stable Work Item identity |
| `workspace_id` | varchar(64) | no | Owning Workspace |
| `kind` | varchar(32) | no | `workspace_analysis` or `objective_research` |
| `title` | text | no | Workbench title |
| `status` | varchar(32) | no | `active`, `waiting_for_review`, `blocked`, `completed`, `failed`, or `cancelled` |
| `current_stage` | varchar(64) | no | Current Research stage |
| `objective_id` | varchar(128) | yes | Confirmed Objective identity |
| `parent_work_item_id` | varchar(64) | yes | Parent Work Item for a derived objective |
| `document_ids` | jsonb | no | Intake-time document scope snapshot |
| `input_revision_ids` | jsonb | no | Current stage input identities |
| `output_revision_ids` | jsonb | no | Accepted stage output identities |
| `requires_user_confirmation` | boolean | no | Explicit user gate |
| `blocked_reason` | text | yes | Current stage rejection or workflow blockage. Scientific gaps belong to the completed analysis. |
| `revision` | integer | no | Optimistic stage version, starting at `0` |
| `created_at`, `updated_at` | timestamptz | no | Record timestamps |

Required constraints are a primary key on `work_item_id`, a Workspace foreign
key with cascade deletion, a self-reference for `parent_work_item_id`, checks
for `kind`, `status`, and non-negative `revision`, and an index on
`(workspace_id, status, updated_at)`.

## `research_work_item_tasks`

This is an immutable association between a Work Item and an Agent Task.

| Column | Type | Meaning |
| --- | --- | --- |
| `work_item_id` | varchar(64) | Work Item identity |
| `task_id` | varchar(128) | Agent Task identity |
| `work_item_revision` | integer | Work Item revision captured when the Task was created |
| `stage` | varchar(64) | Stage when the Task was created |
| `action` | varchar(128) | Requested stage action |
| `created_at` | timestamptz | Association timestamp |

`stage` and `action` describe the association context. They do not duplicate
the Agent Task status.

## `research_work_item_revisions`

This table records stage lineage without copying Research objects.

| Column | Type | Meaning |
| --- | --- | --- |
| `work_item_id` | varchar(64) | Work Item identity |
| `stage` | varchar(64) | Stage that consumed or produced the revision |
| `revision_kind` | varchar(64) | `objective`, `paper_experiment`, `screening_task`, `objective_experiment_selection`, `objective_analysis`, `comparison_group` or `finding` |
| `revision_id` | varchar(128) | Identity owned by a Research repository |
| `role` | varchar(16) | `input` or `output` |

PaperExperiment, Selection, ComparisonGroup, and Finding remain in their owning
Research tables. Follow-up Plan is deferred and has no current Work Item
revision kind. The association table stores only identity, stage, and role.

A `screening_task` output names the accepted reconstruction Task once when
any paper has only screening evidence. Zero selections create no placeholder
link. The selection receipt lives on the analysis. `objective_analysis` stores
the decimal analysis version for the Work Item's Workspace and Objective, even
when the round abstains. Resolve the typed link before using a version because
different revision kinds may share the same numeric value.

## Agent Task ownership

`agent_tasks` gains nullable `work_item_id` and `work_item_revision` fields.
Conversation Tasks continue to use `session_id` and `trigger_message_id`.
Research Tasks use Work Item identity and revision. The two identities are
mutually exclusive. A uniqueness rule on `(work_item_id, work_item_revision)`
prevents two active actions from claiming the same stage revision.

ModelCall records may have a null `session_id` and a `work_item_id`. Operation,
checkpoint, and tool-result records remain Agent Runtime records.

## Direct Task assistant output

A Research Task persists its final assistant output with the Task and Work Item
identity even when it has no Conversation. The output keeps an output identity,
sequence, content, citations, completion status, and timestamps. It is the
source for Workbench and SFT projections. A Research revision is written only
after Research validates that output, so the revision does not replace the
original Agent response.

## Transaction boundaries

## Admission scope identity

The canonical document scope is the sorted, duplicate-free JSON array of
Document IDs. The active same-scope lookup compares that canonical value within
one Workspace and kind. Admission locks the Workspace row before this lookup
and the insert, so concurrent requests for the same scope serialize on the
same lock. The lock is the concurrency invariant. A partial JSONB uniqueness
index is not required by this contract.

Work Item admission locks the Workspace, authorizes the user, normalizes and
validates document IDs, checks the active same-scope item, and inserts or
returns it in one transaction.

Stage commit locks the Work Item, checks `expected_revision` and stage, verifies
the Task, confirms every output document belongs to the Work Item's intake
snapshot, writes the Research revision association, and advances the Work Item
revision in one transaction.

There is no execution-run association table in this target model. Document
preparation state belongs to DocumentPreparation, and research execution state
belongs to Agent Tasks under the Work Item.
