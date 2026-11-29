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
| `GET` | `/api/v1/research-work-items/{work_item_id}/activity` | Read stage and Task activity |
| `POST` | `/api/v1/research-work-items/{work_item_id}/actions` | Select an Objective or advance a stage |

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
- `research_evidence_insufficient`
- `workspace_has_no_papers`

Technical Task failure, insufficient scientific evidence, and a valid but
non-comparable result are separate outcomes. Creating a Work Item confirms
scope admission only. It does not claim that Sources are ready or that an
Objective exists.
