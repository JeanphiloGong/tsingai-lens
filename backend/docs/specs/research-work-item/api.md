# Research Work Item HTTP API

## Status and conventions

This is the target Research Work Item contract. The routes use the `/api/v1`
prefix, the existing authenticated request context, and the standard
`code/message/data/meta` response envelope. The authenticated user is resolved
by the server. Clients never submit a user ID.

Every read and action checks the Work Item's Workspace ownership. An invisible
Workspace or Work Item uses the existing resource-hidden behavior.

The current automatic stage path does not pause for approval or ask the model
to wait for user input. `waiting_for_review` is a Work Item projection for an
explicit user decision such as selecting a candidate Objective. Evidence
insufficiency is recorded as a Research result with a reason. It is not an
Agent Runtime approval state.

Intake implements creation and reopening by ID. Both return the accepted scope
(`work_item_id`, `workspace_id`, `title`, `kind`, `current_stage`, and `document_ids`).
The Workspace list, expanded detail, activity, and actions belong to the Workbench contract.

## Routes

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/v1/workspaces/{workspace_id}/research-work-items` | Accept a fixed document scope |
| `GET` | `/api/v1/workspaces/{workspace_id}/research-work-items` | List visible Work Items |
| `GET` | `/api/v1/research-work-items/{work_item_id}` | Read Work Item detail |
| `GET` | `/api/v1/research-work-items/{work_item_id}/discovery` | Read materialized Discovery Objectives |
| `GET` | `/api/v1/research-work-items/{work_item_id}/activity` | Read stage and Task activity |
| `POST` | `/api/v1/research-work-items/{work_item_id}/tasks` | Create the Agent Task for the current Research stage |
| `POST` | `/api/v1/research-work-items/{work_item_id}/actions` | Select an Objective or advance a stage |
| `GET` | `/api/v1/research-work-items/{work_item_id}/tasks/{task_id}/events` | Stream one Work Item Task |

## Create request

```json
{
  "title": "Compare laser power and porosity",
  "document_ids": ["doc_a", "doc_b"]
}
```

`title` is required and is trimmed to 1–300 characters. `document_ids` is
optional. An empty or omitted list means all documents visible in the Workspace
at admission time. The stored list is a scope snapshot.

When an active Work Item already exists for the same Workspace, kind, and
normalized document scope, the request returns that Work Item. Document order
and duplicate IDs do not change the scope identity. A completed Work Item can
be accepted again as a new Work Item.

## Work Item response

The create endpoint may return the bounded admission projection used to reopen
the accepted scope. The detail endpoint returns the full response below,
including stage, revision, Task, and revision-lineage fields. This keeps the
first admission response small without defining a second Work Item identity.

```json
{
  "work_item_id": "research_123",
  "workspace_id": "ws_1",
  "kind": "workspace_analysis",
  "title": "Compare laser power and porosity",
  "status": "active",
  "current_stage": "preparing_sources",
  "objective_id": null,
  "parent_work_item_id": null,
  "document_ids": ["doc_a", "doc_b"],
  "input_revision_ids": [],
  "output_revision_ids": [],
  "task_ids": [],
  "requires_user_confirmation": false,
  "blocked_reason": null,
  "revision": 0
}
```

`input_revision_ids` and `output_revision_ids` identify Research revisions used
by or accepted from the current stage. `task_ids` identify Agent executions
associated with the Work Item. These are references, not copies of scientific
content or runtime details.

List responses may omit activity and internal runtime fields. Detail and
activity responses must not return raw Operation arguments, ModelCall requests,
hidden reasoning, or complete tool results.

## Discovery result projection

```http
GET /api/v1/research-work-items/{work_item_id}/discovery
```

The response lists every Objective materialized from the parent
`workspace_analysis` Work Item and the corresponding `objective_research` child
Work Item. It is a read projection and does not select, delete, or modify an
Objective.

```json
{
  "work_item_id": "research_parent",
  "revision": 2,
  "status": "active",
  "current_stage": "objectives_created",
  "objectives": [
    {
      "objective_id": "objective_42",
      "question": "How does laser power affect porosity in the selected alloy?",
      "source_relationship_ids": ["relationship_abc"],
      "child_work_item_id": "research_child_42",
      "child_stage": "defining_scope"
    }
  ]
}
```

The Objective IDs and Source relationship IDs are references. Scientific
Evidence is not inferred from this projection. Objective materialization is a
separate Research transaction that validates the completed Discovery Task,
creates all child Work Items, records output revision links, and advances the
parent revision together.

## Work Item Task events

### Start a Research Task

```http
POST /api/v1/research-work-items/{work_item_id}/tasks
```

```json
{
  "expected_revision": 1
}
```

The server locks the Work Item, chooses the action from its current Research
stage, creates the Agent Task, and commits the transaction before execution
starts. The client does not submit `stage`, `action`, or Research revision IDs.
The response contains the accepted `task_id`. The client then opens the Task
events route. For the `reconstructing_experiments` action, completion invokes
Research validation, which parses the accumulated draft, persists immutable
PaperExperiment revisions, links them to the Work Item, and advances its stage
in one PostgreSQL transaction. For the `validating_evidence` action, completion
reads successful canonical Source Operations and accumulated
`propose_evidence_extraction` drafts. Research validates the current document
preparation fingerprint, publishes `ObjectiveEvidence` into the existing
`ObjectiveAnalysisORM.payload.evidence_records` projection, links each Evidence
identity to the Work Item, and advances to `comparing_results` in the same
transaction.

The Task event route uses Server-Sent Events. Every connection starts with a
`task.snapshot` containing the current `checkpoint_revision`, status, and safe
Operation summaries. An active Task then emits events as committed checkpoints
advance:

| Event | Purpose |
| --- | --- |
| `task.snapshot` | Current recoverable Task state |
| `message.delta` | Assistant text increment |
| `operation.requested` | A new Operation checkpoint |
| `operation.started` | Operation execution began |
| `operation.completed` | Safe Operation summary after commit |
| `operation.failed` | Operation failure code and summary |
| `message.citation` | A persisted, authorized citation |
| `message.completed` | Final assistant output committed to the checkpoint |

`sequence` orders events within one connection. `checkpoint_revision` identifies
the persisted recovery point and is independent of `sequence`. The route checks
Work Item ownership and Task association before opening the stream. It never
returns raw tool arguments, ModelCall requests, hidden reasoning, or full
checkpoint contents. A terminal Task returns its snapshot and the client reads
the final assistant output from the Work Item timeline projection.

### Automatic Evidence handoff

The client never submits Evidence JSON or a Source identity after the Task
finishes. The existing completion callback performs the Research handoff.
Only complete `read_source`, complete `inspect_table`, and non-truncated
Sources nested in `inspect_document_sources` can satisfy a Source label. A
Source outside the Work Item document snapshot, an ambiguous locator, or a
stale preparation version rejects the handoff without creating a Research
revision. An extraction with no valid Evidence leaves the Work Item in
`validating_evidence` with `status = blocked` and
`blocked_reason = research_evidence_insufficient`.

## Stage actions

```json
{
  "action": "select_objective",
  "objective_id": "objective_42",
  "expected_revision": 2
}
```

Supported actions are `select_objective`, `continue`, `approve`, and `cancel`.
`objective_id` is required for `select_objective`. Every action supplies the
current `expected_revision`. The service locks the Work Item, validates the
current stage, and rejects a stale revision with `research_revision_conflict`.

## Stable errors

- `research_work_item_not_found`
- `research_document_not_found`
- `research_objective_mismatch`
- `research_stage_action_invalid`
- `research_revision_conflict`
- `research_stage_result_invalid`
- `research_evidence_invalid`
- `research_evidence_source_invalid`
- `prepared_document_input_stale`
- `research_evidence_insufficient`
- `workspace_has_no_papers`

Technical Task failure, insufficient scientific evidence, and a valid but
non-comparable result are separate outcomes. Creating a Work Item confirms
scope admission only. It does not claim that Sources are ready or that an
Objective exists.
