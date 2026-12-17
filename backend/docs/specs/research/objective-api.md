# Research Objective HTTP API

Status: Research module contract. The route implementation is under
`backend/research/controllers/objective_routes.py`. The Objective list now returns the
summary projection below, while the dedicated detail route returns the complete public Objective.
Published experiment results have a separate fixed-version endpoint.

## Conventions

- Routes use the `/api/v1` prefix and the existing authenticated session.
- The authenticated `user_id` comes from the request context. Clients do not submit it.
- Every response uses the `code/message/data/meta` envelope.
- Workspace ownership is checked before reading or changing an Objective.
- Request models reject unknown fields.

## Objective creation paths

- `POST /api/v1/workspaces/{workspace_id}/objective-discovery` accepts selected prepared
Documents and starts a workspace-analysis Work Item whose Discovery Agent Task
records progress in the Work Item timeline.
- Agent `create_objective_candidate` persists a user-approved `chat_assisted` candidate.
- Work Item discovery materializes Objectives and links them to their child Work Items.

## List Objective summaries

`GET /api/v1/workspaces/{workspace_id}/objectives?offset=0&limit=50`

`offset` defaults to `0`. `limit` is optional and has a maximum of `100`. When supplied, the
response contains only fields needed to sort, search, display status, and navigate to an
Objective.

| Field | Type | Meaning |
| --- | --- | --- |
| `workspace_id` | string | Resource boundary in the response envelope |
| `objectives` | object[] | Ranked candidate and confirmed Objective summaries |
| `objectives[].objective_id` | string | Stable Objective identity |
| `objectives[].rank` | integer | Current rank, at least `1` |
| `objectives[].question` | string | Research question |
| `objectives[].material_scope` | string[] | Material scope |
| `objectives[].variables` | string[] | Changed factors |
| `objectives[].outcomes` | string[] | Observed outcomes |
| `objectives[].requested_comparator` | string or null | Requested comparison |
| `objectives[].seed_document_ids` | string[] | Documents that led to the question |
| `objectives[].origin` | enum | `system_discovered` or `chat_assisted` |
| `objectives[].confirmation_status` | enum | `candidate` or `confirmed` |
| `objectives[].active_analysis_version` | integer or null | Current analysis version |
| `objectives[].published_analysis_version` | integer or null | Latest readable published version |
| `offset`, `limit`, `total` | integer | Pagination metadata |

The list response may include `meta.objective_work_items`, an object keyed by
`objective_id`. The projection is present only for Objective Work Items owned by
the authenticated user in the requested Workspace. It is intentionally bounded
to the current Objective page and does not expose checkpoint contents, Operation
arguments, or raw model messages.

| Field | Type | Meaning |
| --- | --- | --- |
| `meta.objective_work_items[objective_id].work_item_id` | string | Linked `objective_research` Work Item identity |
| `status` | string | Work Item state |
| `current_stage` | string | Research stage selected by the Work Item |
| `revision` | integer | Optimistic Work Item revision required to start or retry |
| `document_count` | integer | Number of Documents in the Work Item intake snapshot |
| `requires_user_confirmation` | boolean | Whether the stage is gated from browser execution |
| `blocked_reason` | string or null | Research validation or input reason requiring attention |
| `task_id` | string or null | Latest Task for the current stage |
| `task_status` | string or null | Latest current-stage Task state |
| `error_code` | string or null | Safe technical error code from the Task checkpoint |

A missing map entry means the Objective has no unique linked Work Item. The
browser leaves that Objective read-only. It never treats `objective_id` as a
Work Item ID or guesses between multiple active linked Work Items.

## Read one Objective

`GET /api/v1/workspaces/{workspace_id}/objectives/{objective_id}`

The detail response includes the list summary fields plus the following research and lineage
fields.

| Field | Type | Meaning |
| --- | --- | --- |
| `mechanisms` | string[] | Candidate mechanisms |
| `constraints` | string[] | Research constraints |
| `seed_document_ids` | string[] | Documents that led to the question |
| `excluded_document_ids` | string[] | Explicitly excluded Documents |
| `source_relationship_ids` | string[] | Research relationships used during discovery |
| `confidence` | number | Candidate formation confidence |
| `reason` | string or null | Candidate formation reason |
| `parent_objective_id` | string or null | Parent Objective for a derived question |
| `parent_analysis_version` | integer or null | Published parent version used for derivation |
| `derivation_basis` | object[] | Surviving fixed-version Finding references |
| `created_at`, `updated_at` | string or null | Resource timestamps |

Creator user IDs and tool-call IDs are restricted audit data. They are not returned to ordinary
Objective clients.

## Discovery and result reads

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/v1/workspaces/{workspace_id}/objective-discovery` | Queue discovery from selected prepared Documents |
| `GET` | `/api/v1/workspaces/{workspace_id}/objectives/{objective_id}/scope` | Preview recommended, review, and excluded Documents |
| `GET` | `/api/v1/workspaces/{workspace_id}/objectives/{objective_id}/experiment-analysis?analysis_version={n}` | Read the selected revisions, comparison groups and Findings for a completed version |
| `GET` | `/api/v1/workspaces/{workspace_id}/objectives/{objective_id}/experiment-analysis/export?analysis_version={n}&format=json` | Export the same version as JSON or CSV |

The fixed-version reader returns `analysis_snapshot_not_found` for a discarded
snapshot and `analysis_snapshot_not_completed` for an unfinished version.
The caller needs access to the Workspace. Experiment reconstruction starts from
the [Work Item Task API](../research-work-item/api.md).

### Reading the published experiment analysis

The Objective page uses the `published_analysis_version` returned by the list
or detail response as its read cursor. It then requests
`experiment-analysis?analysis_version={published_analysis_version}`. The
published pointer is advanced transactionally with a successful Finding Task
after the Finding and Work Item output revisions are saved. A scientific
abstention records the unresolved comparison and keeps the previous published
version. If the pointer is null, there is no user-visible experiment analysis
version yet, so the page waits for a completed analysis instead of reading the
active working snapshot.


## Objective Evidence hard cut

Migration `20261207_0117` removes retired Objective Evidence snapshots,
feedback and curation tables, and old Work Item Evidence revision links. A
surviving PaperExperiment graph keeps its immutable revision and
SourceReference values. An excerpt-only analysis version is discarded and its
Objective publication pointer falls back to the latest surviving version. Plans
that cite a removed Evidence ID are downgraded to a draft and require a new
Selection reference before review.
