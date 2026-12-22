# Research Objective HTTP API

Status: Research module contract. The route implementation is under
`backend/research/controllers/objective_routes.py`. The Objective list now returns the
summary projection below, while the dedicated detail route returns the complete public Objective.
Fixed experiment results have a separate versioned endpoint.

## Conventions

- Routes use the `/api/v1` prefix and the existing authenticated session.
- The authenticated `user_id` comes from the request context. Clients do not submit it.
- Every response uses the `code/message/data/meta` envelope.
- Workspace ownership is checked before reading or changing an Objective.
- Request models reject unknown fields.

## Objective creation paths

- `POST /api/v1/workspaces/{workspace_id}/objective-discovery` accepts selected prepared
Documents and starts a workspace-analysis Work Item whose Discovery Agent Task
records progress in the Work Item timeline. Discovery checks that every selected
Document is ready and has a preparation fingerprint and a readable DocumentProfile
before accepting the Work Item. Missing profiles return `research_objectives_not_ready`.
The Task checks these prerequisites again when loading Sources. A paper with only
an earlier classifier remains readable and requires explicit preparation before
inclusion in a new discovery scope.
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
| `analysis_version` | integer or null | Unique succeeded analysis linked to this completed Work Item and Objective, including an abstention |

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

### Reading the completed review and the published findings

Read `meta.objective_work_items[objective_id].analysis_version` for the completed
round and `published_analysis_version` for the published result. They can differ.
Use a single request if they match. Either pointer may be null. Never substitute
`active_analysis_version` or the Work Item revision. Only publication advances
the published pointer, which also controls the Workspace Graph.

Both JSON routes return the requested `workspace_id`, `objective_id` and
`analysis_version`, with `experiments`, `selections`, `comparison_groups` and
`findings`. Historical `paper-experiment-analysis.v1` snapshots retain their
original shape. `objective-evidence.v2` adds `status=succeeded`, `phase`,
`disposition`, `reasons`, `coverage` and `gaps`.

| Disposition | Phase | Evidence |
| --- | --- | --- |
| `coverage_incomplete` | `abstained` | Zero selections and at least one incomplete paper. No gaps. |
| `insufficient_evidence` | `abstained` | Zero selections after complete review. At least one gap grounded in excluded papers. |
| `insufficient_confirmation` | `abstained` | Formal selections exist but synthesis yields no Finding. |
| `conclusion` | `published` | At least one supported Finding. |

Each coverage entry has `document_id`, `status`, `reason`, nullable
`screening_note`, fixed `experiments` references, `source_refs` and `observations`.
An observation retains its statement, limitations, result kind and references.
Each referenced passage preserves the document, `source_fingerprint`,
`source_kind`, `source_ref`, `source_digest` and `quote` from that review.
The browser checks the current preparation before linking to the reader.
A gap carries a server-assigned `gap_id`, `document_ids`, `missing_evidence`,
`why_it_matters` and `resolution_criteria`.

CSV keeps the original measurement columns. Reviewed versions add `phase`,
`disposition`, `reasons`, `record_type` and `record_json`. Each `measurement`
row represents a selected measurement. Each `coverage` or `gap` row contains
the corresponding JSON record, including observations within coverage.
Exports read the same fixed snapshot as the detail endpoint.


## Preserved Objective results

A completed `legacy_snapshot` returns `legacy-objective-analysis.v1` on the
same versioned routes. It includes the original `document_inputs`, historical
`findings`, `legacy_evidence` and `paper_contributions`. `experiments`,
`selections` and `comparison_groups` are empty. Each evidence row preserves
its historical record and excerpt. A link requires a matching frozen input
and current preparation fingerprint. CSV uses `record_type` of `finding` or
`evidence`, with the original object in `record`. Internal diagnostics remain
in the protected archive. Failed and unfinished versions return
`analysis_snapshot_not_completed`.

Migration `20261207_0117` archives the full original records before removing
obsolete storage. Existing active and published versions stay fixed. An
authored snapshot with a fixed Selection keeps the experiment graph. Plans
that lose an Evidence basis require expert review before reuse. A historical
`completed` version appears in the Workspace graph only when the publication
pointer selects it. Historical Findings have `state=legacy_snapshot` and
carry no inferred experiment edges. The [cutover procedure](../../runbooks/chat-retirement.md)
explains how to start a new Work Item without changing these results.
