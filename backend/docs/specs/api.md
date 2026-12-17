# API Contract

This document describes the maintained Lens v1 HTTP contract. The generated
OpenAPI document at `/api/openapi.json` is the field-level runtime reference;
this file owns resource boundaries and cross-endpoint semantics. Detailed
module contracts are maintained in the linked topic directories under `specs/`.

The module-first Conversation and Agent contract is maintained in
[`conversation-agent/README.md`](conversation-agent/README.md). It owns the
target Conversation, Feedback, Task, tree, and persistence semantics.

## Conventions

- Product APIs use `/api/v1/*`.
- API documentation uses `/api/docs`, `/api/redoc`, and `/api/openapi.json`.
- The sibling user-service establishes the HttpOnly `lens_session` cookie.
  Browser identity requests use same-origin `/user-api/v1/*`; Lens business
  requests send that cookie through `/api/v1/*` and resolve it over mTLS gRPC.
- Every business response carries `X-Request-ID`.
- Internal application logs correlate authenticated work by request ID and the
  stable internal user ID. They do not log email addresses, session values, or
  authentication credentials. Process-local background work inherits the
  initiating request and user context.
- A workspace is the primary working scope; a document is a source inside it.
- PostgreSQL is the structured runtime authority.
- GET requests never trigger LLM analysis.
- Retired payloads and endpoints are not accepted through aliases or fallback
  parsers.

Unless an identity/shared endpoint below specifies an HTTP status, existing
failure numbers are business `code` values under HTTP 200. Stable reason strings
are carried in `data.code`.

## Resource Map

### Authentication

Identity HTTP routes belong to user-service: `POST /user-api/v1/login`,
`POST /user-api/v1/logout`, `GET /user-api/v1/me`,
`GET /user-api/v1/me/permissions`. The former Lens `/auth/*` routes are removed.

User-service HTTP errors return a flat object such as
`{"code":"invalid_credentials"}` with the corresponding HTTP error status.
A rate-limited response also includes top-level `retry_after` seconds and the
`Retry-After` header; other errors omit that field. These are user-service
responses; the Lens business envelope below keeps its existing shape.
User-service returns its own JSON contract and HTTP 401/403/409/422/503 errors.
Lens does not keep a second user/permission table or local-auth fallback.

Lens identity rejection uses HTTP 401 / business code `200301` with
`data.code=authentication_required`; unavailable identity uses HTTP 503 /
`200205`; an explicit capability denial uses HTTP 403 / `200203`.
Successful Lens JSON and unrelated existing business failures retain the
`{code,message,data,meta}` envelope; resource-hidden errors remain HTTP 200 /
`200201`. Business clients must read that envelope rather than infer success
solely from HTTP 200. Stable user IDs remain in business/audit records.

### Workspaces, Documents, And Preparation

- `GET /api/v1/workspaces`
- `POST /api/v1/workspaces`
- `GET /api/v1/workspaces/{workspace_id}`
- `DELETE /api/v1/workspaces/{workspace_id}`
- `GET /api/v1/workspaces/{workspace_id}/agent-permission-policy`
- `PUT /api/v1/workspaces/{workspace_id}/agent-permission-policy`
- `GET /api/v1/workspaces/{workspace_id}/documents`
- `POST /api/v1/workspaces/{workspace_id}/documents`
- `POST /api/v1/workspaces/{workspace_id}/documents/{document_id}/preparation`
- `GET /api/v1/workspaces/{workspace_id}/documents/{document_id}/preparation`
- `POST /api/v1/workspaces/{workspace_id}/source-archives`

A Workspace groups current Documents. Each Document independently owns its
preparation status, current Source structure, and current DocumentProfile. The
document preparation endpoints are
restricted to the authenticated Workspace owner and return `200201` for other
users.
Document upload accepts the optional query parameter `reuse_existing=true` for
retrying an uncertain upload outcome. If the normalized content already exists
in this Workspace, the server returns that Document with `200`, preserving its
identity, filename, and preparation state. Content matching uses server-side
SHA-256; a matching filename alone never selects an existing Document. The
default remains `false`, with duplicate content returning `200100`. Neither mode
starts preparation automatically; the caller uses the returned Document ID with
the existing preparation command. Ownership and upload validation apply before
recovery just as they do before an ordinary upload.

The preparation command starts only the named Document; it does not prepare other
Workspace members or discover Objectives. Paper Map construction is a lazy
Objective-core operation over an explicit ready-document selection. The
preparation response returns the current state owned by `document_preparations`,
including stage, progress, warnings, errors, and fingerprints. It does not
expose a run identity or filesystem path. Scientific artifacts are addressed
by their owning Document, Objective, analysis, Finding, or Evidence identities.

`GET /api/v1/workspaces` is the workspace-picker projection. Each item
contains workspace identity, name, description, status, paper count, and
compact current-document rows (`document_id`, filename, media type, status,
size, and timestamps). It intentionally omits storage keys, SHA-256 values,
parser versions, and preparation fingerprints. Use the workspace detail or
document-list endpoints when those operational fields are required.

At most one Document Preparation state may be processing for a Document.
Repeated requests reuse that active state. A completed preparation is reusable only when
its input fingerprint still matches the current document bytes, parser version,
and Profile version, the Document is ready, and its Source and completed Profile
still exist. A technically failed Profile is never a reusable completed result,
even when an older run incorrectly recorded success. Source and Profile fingerprints are tracked separately so
a downstream Profile change resumes from the latest still-valid stage. Different
Documents may prepare concurrently. Paper Map reuse has its own fingerprint,
which includes the selected Document preparation fingerprint and Paper Map
policy/prompt versions.
One failed or processing Document does not block upload, preparation, Objective
discovery, or analysis over other ready Documents.

### Workspace Graph

These reads require the Workspace owner. They project current papers, parsed
paper structure, Objectives and their published evidence without starting
analysis or writing graph records. Node IDs are opaque. Use the returned IDs
for subsequent reads.

- `GET /api/v1/workspaces/{workspace_id}/graph` returns only the Workspace by
  default. With `root_node_id` it returns one hop around that node by default.
  `depth` (0-3) traverses in both directions. `limit` (1-200, default 80)
  counts the center and all returned nodes. `truncated` indicates that the
  node limit omitted reachable nodes.
- `GET /api/v1/workspaces/{workspace_id}/graph/nodes/{node_id}/neighbors`
  returns the center and one page of direct neighbors. `direction` is `in`,
  `out`, or `both` (default). `limit` (1-200, default 20) counts distinct
  neighbors, not edges. Continue with `cursor=next_cursor` until it is null.
  Restart pagination if the center, direction, filters, page size or ordered
  neighbor IDs change (`data.code=invalid_graph_cursor`).
- `GET /api/v1/workspaces/{workspace_id}/graph/nodes/{node_id}` returns `node`,
  `attribute_items`, unique neighbor counts (`relation_counts`) and up to five
  neighbor summaries per relation kind (`relations`). Sections, paragraphs,
  tables and figures also return `source`, a link to the original location
  with its document, reference, page and parsed version, or null if no locator
  exists. This link does not carry a citation excerpt (`quote`).

Both graph pages accept comma-separated `node_types` and `edge_types`, always
retain the center and preserve edge direction. Edges expose `id`, `source`,
`target` and `kind`. The same relationship keeps its ID when read from either
endpoint. Nodes expose only `id`, `kind`, `name` and `state`.
Structure edges follow the Document tree. A new Source
fingerprint gives the parsed nodes new IDs. Missing or unauthorized Workspaces
return `workspace_not_found`; nodes outside the authorized projection return
`graph_node_not_found`.

#### Published Findings and evidence

Expanding a Workspace still returns only papers and Objectives. An Objective
has `has_finding` edges only for its current successful, published analysis.
A newer unfinished or failed analysis does not replace that publication.
After republication a removed Finding returns `graph_node_not_found` as a
graph root, neighbor center or detail target. Node IDs cannot select history.

| From | Outgoing relationships |
| --- | --- |
| Finding | `uses_experiment` to the fixed experiment revisions selected directly or included through its comparison groups |
| Paper | `has_experiment` to experiments used by published Findings |
| Experiment | `has_variant`, `uses_test_condition`, `has_comparison`, and `has_measurement` for measurements without a variant |
| Variant | `has_parameter` and `has_measurement` |
| Comparison | `compares_variant`, `compares_measurement` and `supported_by` |
| Measurement | `uses_test_condition` and `supported_by` |

Measurement and comparison details return `sources`, a list of original
links with a required `quote` per citation. Identical citations appear once.
Different excerpts from the same table keep separate quotes but share the
table node with the paper structure. Use `direction=in&edge_types=supported_by`
on that table to find the measurements and comparisons that cite it. When a
paper is reparsed, a published citation keeps its old `node_id`, `source_version`
and excerpt, with `unavailable_reason=source_version_changed`.

Finding details aggregate only their supporting citations in `sources` and
include research conditions in `attribute_items`, `limitations`, and the
`evidence_edge_ids` to highlight among loaded edges. `finding` contains only
`objective_id` and `finding_id` for navigation to the published result.

### SFT Dataset Candidates

`GET /api/v1/sft/candidates` returns the global training-data candidate
projection. The endpoint requires the global `training_data.read` permission.
It is a read-only Dataset workbench surface and does not start candidate
processing or export generation.

Optional filters:

- `completed_from` and `completed_to` use ISO 8601 timestamps, with the upper
  bound exclusive;
- repeated `task_families` values filter task families;
- `status` accepts `ready`, `excluded`, or `failed`;
- `sort` accepts `oldest` (default) or `newest` by completion time;
- `offset` defaults to `0` and `limit` defaults to `50`, with a maximum limit
  of `200`.

The successful response uses the normal API envelope. Its data contains
`summary`, `items`, `total_count`, `offset`, and `limit`. The summary reports
waiting, processed, failed and exportable counts. Each item contains the
candidate identity, source task and output identity, completion time, task
family, feedback, annotation, decision, and deterministic `split`. Research
Finding Dataset exports remain separate Objective and Workspace research APIs.

`GET /api/v1/sft/candidates/{candidate_id}` returns one completed Candidate's
safe detail projection. It contains redacted messages, ordered Transcript tool
summaries, safe artifacts and validated citations. Operation arguments,
Provider requests, hidden reasoning and checkpoints are excluded. A missing or
unreviewable Candidate returns the normal HTTP 200 error envelope with
`data.code=candidate_not_found`.

SFT export requires the global `training_data.export` permission.

- `GET /api/v1/sft/exports/preview` returns `exportable_count`, `split_counts`
  for train, validation and test, `estimated_bytes` for uncompressed audit and
  training rows, and the server-selected `dataset_contract`.
- `POST /api/v1/sft/exports` evaluates the filters at confirmation time and
  records the selected Candidate IDs. The export ZIP is generated in this request.
- `GET /api/v1/sft/exports/{export_id}` returns ExportRun status, row count, and
  ZIP digest. A storage failure records `failed` with `error=export_failed`.
- `GET /api/v1/sft/exports/{export_id}/download` serves the stored ZIP for a
  completed run and verifies its digest. An unavailable file, including a
  historical stream export without a stored file, returns
  `data.code=export_artifact_unavailable` in the HTTP 200 error envelope.

Preview accepts `completed_from`, exclusive `completed_to`, repeated
`task_families` query values, optional `status` using the Candidate list values,
and up to 25 repeated `candidate_ids` values to restrict an export to selected
rows. Creation takes the same filters in its JSON body. Preview is read-only
and reports eligible records at the time of the request. Creation reapplies
dataset eligibility within the supplied scope and freezes the resulting records.
Export status includes nullable `download_expires_at`. Current exports have no
scheduled expiry.

New ZIPs contain `audit/dataset.jsonl`, `training/train.jsonl`,
`training/validation.jsonl`, `training/test.jsonl`, `manifest.json`, and
`quality-report.json`. Audit rows retain Candidate provenance and normalized
tool metadata. Training rows carry message roles and content up to the selected
Assistant output and use stable splits by Task ID. A valid training row needs
a user message and a nonempty selected Assistant answer. The manifest records
`sft-export-2`, the filter snapshot, split counts, and file digests. The quality
report records the IDs and reasons of excluded Candidates within the filter scope.
Both delivery modes use stored bytes, so later Candidate updates cannot change
an existing download.

PDF uploads are opened with the Source PDF engine before persistence. A damaged,
incomplete, password-protected, or otherwise unreadable PDF returns `200100` and is
not added to the workspace. This check establishes parser readability only;
scientific structure extraction happens during that Document's preparation.
A later parser or runtime failure sets only that Document and run to `failed`.
A recoverable model-classification failure preserves the parsed Source, leaves
the Document `stored`, and returns a `partial_success` run with a failed
`document_profile` node and a retryable warning. A subsequent preparation request
reuses the Source and retries classification. A successfully completed but
scientifically uncertain classification remains reusable. Only completed
preparation makes the Document ready for Objective scope selection.
Run-level and node-level preparation errors use safe stage-specific messages,
including historical records read through list and detail endpoints. Internal
exceptions remain in logs and traces rather than the public response.
Paper Map failures belong to Objective discovery/analysis and do not change the
Document preparation run. All such failures stay technical; they do not claim
scientific absence.

The source archive request accepts between one and 100 unique workspace
`document_id` values with at most 256 MiB of persisted source bytes and returns an
`application/zip` attachment. The archive contains the selected original
uploads under `sources/` plus `manifest.json` with their stable document IDs,
archive paths, media types, sizes, and SHA-256 digests. Selection is atomic: a
missing, oversized, unsafe, unavailable, or integrity-failing source prevents
the complete archive from being returned.
An unknown selected ID returns `200201 workspace_source_document_not_found`.
An oversized selection returns `200100 workspace_source_archive_too_large`
before any selected Source bytes are read.
Persisted metadata whose bytes are unavailable, unsafe, or fail integrity
verification returns `200204` with the corresponding bounded
`workspace_source_*` code; storage paths are never returned.
The endpoint does not infer which papers failed. Parsing, Paper Map, and
Objective analysis retain ownership of their failure states. Clients select
IDs from `Workspace.documents` or from stage-specific failure lineage.

The preparation command has no request body and runs the canonical Source and
DocumentProfile preparation sequence. It starts a process-local asyncio task
and returns immediately. Clients read persisted state through the preparation
GET endpoint. This handoff is not an external durable queue.

### Shared Model Connections

The [model connection API](model-connections/api.md) defines the user catalog
and administrator configuration endpoints. Its
[data model](model-connections/data-model.md) defines connection storage,
encrypted credentials, and administrative audit records.

#### Chat Connection Binding

The send command accepts an optional `model_connection_id`. The accepted Task
stores the selection and its execution resolves the model connection. The
connection ID remains bound to the Task during continuation. Provider calls
record their actual connection and model in the internal ModelCall audit.
[Task API](conversation-agent/task-api.md)

### Research Agent Chat

The Agent Registry supplies tool schemas. Operations marked as requiring approval
wait for a decision on their stored argument digest. Tool handlers validate
access to the resources they use.

- `POST /api/v1/conversations`
- `GET /api/v1/conversations?workspace_id={workspace_id}`
- `GET /api/v1/conversations/{conversation_id}`
- `PUT /api/v1/conversations/{conversation_id}/pin`
- `PUT /api/v1/conversations/{conversation_id}/title`
- `DELETE /api/v1/conversations/{conversation_id}`
- `GET /api/v1/conversations/{conversation_id}/messages`
- `POST /api/v1/conversations/{conversation_id}/messages`
- `POST /api/v1/conversations/{conversation_id}/messages/{message_id}/edits`
- `GET /api/v1/conversations/{conversation_id}/tree`
- `POST /api/v1/conversations/{conversation_id}/forks`
- `PUT /api/v1/conversations/{conversation_id}/messages/{message_id}/feedback`
- `DELETE /api/v1/conversations/{conversation_id}/messages/{message_id}/feedback`
- `POST /api/v1/conversations/{conversation_id}/tasks/{task_id}/operations/{operation_id}/decision`

Model-call records are internal. Public Chat APIs no longer expose their list
or detail.

[Conversation V3](conversation-agent/conversation-api.md) exposes conversation metadata,
the selected message path, and [answer feedback](conversation-agent/feedback-api.md)
under `/api/v1/conversations`. Its path-conflict and resource errors use HTTP `409`
and `404` with `meta.error_code`.

The target contract defines how explicit Fork assigns new Message IDs and
preserves source execution ownership. [Tree API](conversation-agent/tree-api.md#3-explicit-fork)

Conversation owns selected message paths, editing, Fork and soft deletion.
Agent owns Task execution, revisions, events, and Operation decisions. The
browser uses `items[].can_rate` and `items[].my_feedback` to display answer
ratings. PUT saves a rating and DELETE withdraws it with HTTP 204. The rating
is keyed by the authenticated user and the final assistant message.
[Conversation API](conversation-agent/conversation-api.md) ·
[Task API](conversation-agent/task-api.md) ·
[Answer Feedback API](conversation-agent/feedback-api.md)

The Agent Registry controls the available tools. The Workspace Agent permission
policy endpoints return and update the owner-scoped default mode (`auto`,
`confirm`, or `read_only`) with an optimistic `revision`. An update must carry
the revision last read by the owner. A stale revision returns business code
`200204` with `data.code=workspace_permission_policy_conflict`; a different
owner receives the existing hidden-resource response. Each new Conversation or
Research Task records the Workspace mode and revision at acceptance. Resuming a
Task loads its stored snapshot. Migration `20261213_0125` initializes older Tasks
from their Workspace policy at migration time and preserves their approval status.
Migration `20261216_0129` backfills missing Operation policy evidence without
changing pending approval status or argument digests.

Conversation-level permission-setting endpoints remain retired. Answer ratings
are saved in `chat_message_feedback`. The former analysis, case, dataset, and
export surfaces were retired with the legacy Chat storage.
[Chat retirement](../runbooks/chat-retirement.md)

### Research Work Items

The long-lived Research Work Item and its stage handoffs are defined in the
[Research Work Item contract](research-work-item/README.md). Direct Research
Tasks own execution and checkpoints under that Work Item.

### Research Objectives And Experiment Results

Research work is organized through the [Research Work Item contract](research-work-item/README.md).
A Workspace-level Work Item admits the document scope and runs Discovery. Discovery
creates every valid Research Objective and an `objective_research` child Work Item
in one transaction. There is no separate Objective confirmation request and no
independent source-fact stage.

The Workspace also exposes [Objective discovery, list, detail and scope reads](research/objective-api.md).

The maintained Work Item routes are:

- `POST /api/v1/workspaces/{workspace_id}/research-work-items`
- `GET /api/v1/research-work-items/{work_item_id}`
- `GET /api/v1/research-work-items/{work_item_id}/timeline`
- `GET /api/v1/research-work-items/{work_item_id}/discovery`
- `POST /api/v1/research-work-items/{work_item_id}/messages`
- `POST /api/v1/research-work-items/{work_item_id}/tasks`
- `GET /api/v1/research-work-items/{work_item_id}/tasks/{task_id}/events`

The create request accepts a title and an optional document ID list. The list is
normalized, authorized against the Workspace, and stored as the Work Item's
intake scope. An omitted or empty list means the current Workspace documents at
admission. Discovery and later Objective analysis use that scope until a new
Work Item admits another document. A Work Item detail includes its current stage,
optimistic revision, associated Task IDs, input and output Research revision
IDs, and parent or Objective identity. It does not expose raw Operation arguments,
ModelCall requests, hidden reasoning, or full checkpoint contents.

The Discovery Task reads ready Document Profiles, Source structure, and Paper Map
navigation data, then inspects exact Sources through the Research Agent. The
model proposes source-grounded Objective candidates. Research Service validates
those candidates, materializes every Objective and child Work Item, records the
output revision links, and advances the parent Work Item. A candidate is never
itself treated as scientific evidence.

An Objective Work Item reconstructs one or more paper experiments incrementally.
The model reads the Sources needed for the current experiment and submits a
structured draft through the Research Agent capability. The runtime stores the
draft in Operation results and checkpoints so a later Task can continue it.
Research Service validates source labels, allocates the immutable
`PaperExperiment` revision, and links the revision to the Work Item. The same
experiment can be supplemented by a later Task without mutating a published
revision.

The target result chain is:

```text
Research Objective
  -> PaperExperiment revision
  -> ObjectiveExperimentSelection
  -> ComparisonGroup when cross-paper comparison is justified
  -> Finding or scientific abstention
  -> Follow-up Plan
```

Source references remain attached to experiment fields, selections, comparison
members, Findings, and plans. They identify the exact Source used for a claim.
The fixed experiment version retains those references. The experiment analysis projection exposes
fixed experiment revisions, selections, comparison groups, and Findings through:

- `GET /api/v1/workspaces/{workspace_id}/objectives/{objective_id}/experiment-analysis?analysis_version={n}`
- `GET /api/v1/workspaces/{workspace_id}/objectives/{objective_id}/experiment-analysis/export?analysis_version={n}&format=json|csv`

The Objective page first reads the Objective summary and takes its
`published_analysis_version`. When that pointer is present, the page passes the
same value as `analysis_version` to the experiment-analysis route. The pointer
is written only when the active Finding analysis produces at least one published
Finding. An analysis with insufficient confirmation records an abstention and
leaves the previous published pointer unchanged. When no version is published,
the page shows the Objective as awaiting analysis rather than reading the active
working version as a user-visible result.

These read routes require a positive analysis version and never infer a later
experiment revision. A partial experiment remains an auditable archive until a
source-grounded selection can use it. When comparisons are not scientifically
comparable, the Research result records an abstention with its limitations and
keeps the Work Item out of a false successful conclusion.
Finding responses keep the existing projection fields used by the Objective
workspace, including the statement, factors, outcome, direction, status,
certainty, limitations, Selection IDs, and ComparisonGroup IDs.

### Work Item Task Events

`POST /research-work-items/{work_item_id}/tasks` creates or explicitly retries the Agent Task for the
current stage after checking the Work Item revision. A retry supplies the exact
`retry_task_id` from the current failed, cancelled, or Research-rejected stage
attempt. The response returns the accepted `task_id`. The client opens the
Task event stream to render committed assistant text and safe operation
summaries while the Research Agent works. The
stream supports `task.snapshot`, `message.delta`, `operation.requested`,
`operation.started`, `operation.completed`, `operation.failed`,
`message.citation`, and `message.completed`. `sequence` orders events within a
connection. `checkpoint_revision` is the persisted recovery cursor. Refreshing
a page starts from the snapshot and continues from the committed checkpoint.
Opening the event stream runs the accepted Task and invokes the Research
completion handler. The start route accepts `defining_scope`,
`reconstructing_experiments`, `selecting_experiments`, and
`synthesizing_findings`. A successful
experiment handoff saves the PaperExperiment revisions and advances the Work
Item to `selecting_experiments`. A successful Selection Task materializes the
formal Selection revision and advances the Work Item to
`synthesizing_findings` in the same transaction. A successful Finding Task
materializes ComparisonGroup and Finding records and completes the Work Item.
Selection, comparison and Finding reads use the fixed analysis graph.

### Documents And Source Verification

- `GET /api/v1/workspaces/{workspace_id}/documents/profiles`
- `GET /api/v1/workspaces/{workspace_id}/documents/{document_id}/profile`
- `GET /api/v1/workspaces/{workspace_id}/documents/{document_id}/content`
- `GET /api/v1/workspaces/{workspace_id}/documents/{document_id}/markdown`
- `GET /api/v1/workspaces/{workspace_id}/documents/{document_id}/source`
- `GET /api/v1/workspaces/{workspace_id}/documents/{document_id}/figures/{figure_id}/image`
- `GET /api/v1/workspaces/{workspace_id}/references`
- `POST /api/v1/workspaces/{workspace_id}/references/build`

The document reader shows parsed paper content and supports precise Source
navigation. A Finding SourceReference link names the owning document, stable
`source_ref`, and page when available. Internal Source IDs are audit/navigation
parameters, not visible paper titles.

The document-profile list accepts `offset`, `limit`, and optional `query` and
`doc_type` filters. `query` performs case-insensitive matching against the
profile description. `doc_type` accepts
`experimental`, `review`, `mixed`, or `uncertain`. Profile items contain
`document_id`, `doc_type`, `description`, `source_fingerprint`,
`profile_fingerprint`, `profile_version`, and `generated_at`;
workspace ownership and filenames remain on the workspace's Document records.
All active criteria are combined before
pagination. `total` is the number of matching profiles, `count` is the current
page size, and `summary.total_documents` remains the complete profiled
workspace size.

The browser comparison overview has no separate comparison aggregate endpoint.
It reads the Objective list and each published Finding list described above.
Legacy research-view, Materials, comparable-result and Evidence-card routes
are not part of the maintained HTTP contract. For graph traversal use the
[Workspace Graph](#workspace-graph) reads above.

## Error Contract

All application JSON success and failure responses use HTTP 200 and
`{code, message, data, meta}`. `code` is numeric, `meta` is null unless supplied,
and an absent result has `data: {}`. Successful commands, including creation,
queuing and deletion, use `code: 200`; queued/running is expressed by the result's
own execution state. The schema in OpenAPI describes the envelope around each
existing response model.

| Business code | Meaning |
|---|---|
| `200` | Success |
| `200000` | Unexpected internal failure; diagnostic details stay in server logs |
| `200100` | Invalid external input or rejected request decision |
| `200201` | Resource missing or hidden from the caller |
| `200202` | Method not allowed |
| `200203` | Permission denied |
| `200204` | Stale version, invalid state, approval or write conflict |
| `200205` | Required work could not be scheduled or a dependency is unavailable |
| `200301` | Missing/expired authentication or invalid login credentials |

Stable reason strings and relevant resource IDs live in `data`, for example:

```json
{
  "code": 200204,
  "message": "The published analysis has changed. Reload before generating a summary.",
  "data": {"code": "summary_stale_analysis"},
  "meta": null
}
```

The centralized handlers cover explicit application errors, framework not-found
and method errors, request validation, and unexpected exceptions. Builtin
`ValueError`, `FileNotFoundError`, or `RuntimeError` is not automatically a client
error. Public messages never include provider responses, credentials, or stack
traces. Request correlation remains available through `X-Request-ID`.

File successes keep their media type and bytes, with encoded `filename*` headers
where applicable. Document Source and figure reads always use
`inline; filename*=UTF-8''` followed by the percent-encoded filename.
SSE successes remain `text/event-stream`. A failure before a
file/SSE response starts uses the JSON envelope. After SSE starts, failure uses
an `error` event; cancellation still releases the stream and execution lock.
An enqueue failure after saving feedback reports the saved feedback ID, and an
analysis scheduling failure reports its already allocated version. These
failures do not imply that earlier durable writes were rolled back.

## Frontend Integration

- Use same-origin requests through the shared API helper; `requestJson` returns
  `data` and raises `ApiError` for any business code other than 200.
- Authentication expiry uses `200301` plus `authentication_required`; an HTTP
  status or arbitrary error string is not an authentication decision.
- `requestBlob` checks JSON failures before downloads, keeps actual file bytes,
  and unwraps ordinary successful JSON exports. SSE readers verify the response
  media type before parsing events.
- Subscribe to Work Item Task SSE while a Research Task is active and restore
  from its checkpoint snapshot after refresh.
- Show Task failure, scientific abstention, and non-comparable results as
  distinct states.
- Read fixed PaperExperiment, Selection, ComparisonGroup, and Finding
  projections for a Work Item revision.
- Render each SourceReference with its `source_ref` and page for document
  navigation.
- Submit follow-up plans against the current Objective and Finding revisions.

## Related Docs

- [Research Objective and Finding contract](../../../docs/contracts/research-objective-workspace-contract.md)
- [Persistence model](../architecture/persistence-model.md)
- [Backend architecture overview](../architecture/overview.md)
