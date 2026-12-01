# Backend Module Overview

## Purpose

The backend turns uploaded papers into traceable document-level preparation and
then performs research only over papers the researcher explicitly selects.

## Start Here

Read this page first, then follow the first entry point that matches the task:

| Research step | First code entry point | Reads | Calls the LLM | Persists |
|---|---|---|---|---|
| Upload a paper | `controllers/source/workspace_routes.py:upload_workspace_document` | upload bytes | No | Document and original bytes |
| Prepare one paper | `pipeline/application/document_preparation_runner.py:accept_document_preparation` | current Document and source file | Profile stage only; Docling parses the PDF | Source, Profile, Pipeline Run |
| Map selected papers | `research/discovery/application/paper_map_service.py:build_document_paper_map` | prepared Source, Profile, tree | Extraction and signal reconciliation | None directly; input service stores map |
| Form candidate questions | `research/controllers/objective_routes.py:discover_workspace_objectives` | selected ready Documents and Paper Maps | Yes | candidate Objectives |
| Create or confirm a question | `application/core/objectives/objective_authoring_service.py:create_chat_assisted_candidate` or `confirm_objective` | exact candidate or approved arguments | No | Objective |
| Analyze one confirmed question | `research/controllers/objective_routes.py:start_workspace_objective_analysis` | frozen Objective and ready Documents | Yes | analysis version, Evidence, Findings |
| Conversation send | `conversation/application/send_message.py` | Message path and canonical Sources | Yes, through Agent Task execution | messages, Operations, approvals |

The normal reading path is:

```text
HTTP controller -> application use case -> concrete repository -> PostgreSQL
                         |
                         +-> scientific stage -> model when needed -> grounded records
```

Start with the owning application README before opening a large service file.
Controllers parse requests, resolve the session with `Depends(get_current_user_id)`,
and shape HTTP responses; owning application functions authorize resources and organize work; domain records express scientific objects and their
invariants; repositories own SQL and record mapping; infrastructure supplies
database sessions, ORM tables, parsing, and model access.
The scientific meaning belongs to the Core services and analysis stages.

[`../../main.py`](../../main.py) configures routes and middleware and owns the
startup/shutdown lifespan. It binds the database session factory, creates file
resources in their infrastructure modules, creates and closes the mTLS identity
client (`infra.identity.client.Client`), and gives the Chat session service its
tools and runtime limits. For each new Chat turn or approval continuation, the
service creates a model client from the selected database connection and closes
it after execution. Shared instances live with their actual owners:
`application.chat.session_service.ChatService`,
`infra.persistence.file.workspace_files.Workspace`, and
`infra.persistence.file.object_store.Store`. Modules declare these names without
creating clients or directories during import. Chat controllers call
`session_service.ChatService` directly. File-facing application functions use
the owning file module's instance internally; controllers pass research input
and the authenticated actor, not storage dependencies.
Repositories expose concrete singletons beside their implementations.
Preparation, discovery and analysis are queued in PostgreSQL and executed by
concrete scripts. Feedback and dataset sample entry points similarly create
only their own database and model resources. Each independent worker owns its
operation, file resources and heartbeat and closes its resources on exit.
The optional synchronous Finding summary owns a separate request client with
its existing budget. On shutdown the Web lifespan cancels and awaits active
Chat tasks, closes the identity client, then disposes the database engine. The same
cleanup runs for resources already created when startup fails. Each Web worker
process owns one set of shared instances; overlapping applications with
different bindings in the same process are not supported. Browser disconnect
still leaves the Chat turn running.
The four legacy snapshot handlers remain unmounted.

`controllers/exception_router.py` owns the four centralized exception handlers;
`utils/response.py` owns the HTTP 200 JSON envelope. Actual operations raise
explicit application errors at their owning input, authorization, or state
boundary. Unexpected database, filesystem, or provider failures remain server
failures; builtin exception types and message substrings do not classify them.
The public contract is specified in [the API reference](../specs/api.md).

For Paper Maps, read `paper_research_map_service` as the coordinator. It orders
Source selection, bounded extraction, optional expansion, reconciliation, and
status assessment. `paper_map_sources.py` selects Sources and builds windows;
`paper_map_extraction.py` assembles and fits windows, performs model calls,
structured-output recovery, and
window-result normalization; `paper_map_aggregation.py` owns merging, signal
reconciliation, and map status. This separation is structural: the scientific
selection rules and persisted Paper Map contract remain unchanged.

HTTP, tool, model and Source-parser inputs are parsed by their owning boundary.
Application methods pass those values and domain objects directly. Repositories
construct stored results beside the query and write fields beside the mutation;
they do not expose general model codecs. Controllers and Agent outputs assemble
their own responses. Scientific matching, stable identities, Source ownership,
approval and revision rules remain with the operations that own them.

## Find The Modification Point

| Your question | Read next |
|---|---|
| How does a file become a ready paper? | [Source](../../application/source/README.md) |
| How are questions discovered, created, and confirmed? | [Objectives](../../application/core/objectives/README.md) |
| Why did a Source become Evidence, or fail to support a Finding? | [Analysis](../../application/core/objectives/analysis/README.md) |
| Why did the Agent read a tool, ask permission, or stop? | [Conversation and Agent](../specs/conversation-agent/README.md) |
| Where are records stored and reloaded? | [Persistence model](persistence-model.md) |
| Which test should accompany my change? | [Backend tests](../../tests/README.md) |

Read the module's entry method, its result type, and its nearest scenario test
before editing. A new capability needs a handler, registry entry, and policy;
a changed scientific stage needs its owner and checkpoint-version review. There
is no second implementation for Agent callers. Public HTTP contracts remain in
[`../specs/api.md`](../specs/api.md), not in duplicated module schemas.

For a first change, follow one paper all the way through the owning scenario
test before editing. For example, a broken table layout starts in
`analysis/table_repair.py` and its P004 table regressions, not in Finding
synthesis. Record the current result, change that owner, run its focused tests,
then run the four-paper integration flow. The test guide below each module
identifies the command and any database prerequisites. API, stored-record, and
scientific-rule changes require their own explicit contract review; a code move
alone should not alter them.

## Real-World Chain

For a materials researcher comparing how a process variable affects an outcome:

1. Add candidate papers to a Workspace.
2. Prepare each paper independently into readable Source structure and a coarse
   DocumentProfile.
3. Inspect readiness and select the papers relevant to the current question.
4. Build or reuse a bounded PaperMap only for that exact ready-paper selection,
   then discover candidate Objectives, or use a researcher-authored Objective.
5. Confirm an Objective and select the ready papers to analyze.
6. Extract Source-backed facts within each paper, reconstruct experiments, and
   preserve missing, failed, and non-comparable cases.
7. Compare compatible evidence across papers and publish Findings with exact
   Source traceback.

For example, a researcher asks whether build-platform preheating changes steel
elongation. One paper's tensile table reports the values; Methods identifies
the preheated and non-preheated specimens. Analysis must inspect and ground
both before binding them. A review of the same topic is a citation lead, not an
independent measurement. The researcher can inspect the resulting Source links
and decide whether missing controls warrant another question or a research plan.

Preparation stops at readiness. Explicit selection starts discovery or analysis;
discovery does not authorize analysis. A user-supplied question may bypass
candidate discovery. For Agent writes, exact user approval is required before
execution. Successful analysis publication is automatic; expert review is a
separate human action.

Technical retries, JSON repair, and provider limits support these steps but do
not become scientific states.

## Ownership

```text
Workspace
  -> current Documents

Document
  -> one active preparation Pipeline Run at most
  -> current SourceDocument
  -> current DocumentProfile
  -> optional current PaperMap (lazy, selected by Objective work)

Objective discovery
  -> exact selected ready Documents

ObjectiveAnalysis
  -> frozen document_id + preparation_fingerprint inputs
  -> PaperExperiment revision
     -> ObjectiveExperimentSelection
  -> optional ComparisonGroup
  -> Finding

Human- or Agent-authored analysis versions keep their immutable authored
Evidence/Finding snapshot; they do not participate in the automatic
PaperExperiment write path.
```

Workspaces only assemble Documents. Readiness and preparation failures belong
to each Document. One failed or processing Document does not block uploads,
preparation of other Documents, Objective discovery from ready Documents, or
analysis of an explicitly selected ready subset.

## Runtime Boundaries

- `controllers/` parses HTTP and shapes responses.
- `application/source/` owns Workspace and Document preparation use cases.
- `application/core/` owns scientific preparation, Objective discovery, and
  Objective analysis.
- `conversation/` owns message paths, answer ratings, and Conversation Agent composition.
- `agent_core/` owns generic Task execution, checkpoints, tools protocol, and
  approvals. `conversation/agent/` and `research/agent/` own their separate
  Registries and prompt profiles. Conversation and Research records reference
  the scientific domain objects owned by `application/core/`.
- `domain/` owns business objects, evidence, invariants, and business transitions.
- [`repositories/`](../../repositories/README.md) owns concrete PostgreSQL
  repositories, their query results, and storage mappings. Application operations
  import concrete repository instances directly; domain objects do not depend
  on them.
- `infra/` owns database connections, ORM tables, shared transactions, object
  storage, model providers, and parsing.

PostgreSQL stores structured current state and analysis history. Object storage
stores uploaded and extracted bytes. Local files are disposable runtime scratch.

## Model Responsibilities

Follow one complete research and feedback cycle when placing a field: the
researcher selects prepared papers, confirms a question, inspects the resulting
evidence, challenges an answer, then confirms a corrected training sample and
exports a frozen revision. Objects describing those decisions and evidence are
domain models. Run progress, database rows, and HTTP shapes support that cycle
but have separate owners.

| Model family | Domain responsibility | Execution, storage, or HTTP owner |
| --- | --- | --- |
| Source and Workspace | Current paper membership, readable document structure, complete tables, source identities and preparation provenance | Repositories map ORM rows and artifact payloads; controllers own HTTP fields |
| Core | Research questions, paper experiments, selections, comparison groups, evidence and Findings with their scientific rules | `ObjectiveAnalysis` and its execution status live in `repositories/objective_repository.py` |
| Conversation and Agent | Owned message paths, Workspace scope, selected Sources, execution state and Operation decisions | ConversationRepository owns paths. AgentTaskRepository owns checkpoints, Operations and ModelCall audit. |
| Feedback | User ratings on saved Conversation answers, keyed by user and message with a response digest | Conversation Feedback owns synchronous rating writes and reads |
| Goal | Authored experiment-plan content, immutable revision identity and revision-conflict rules | Repositories own record persistence; controllers validate requests and format responses |
| Evaluation | Reference items, prediction snapshots, scores, failure judgments and expert Finding review | `evaluation_repository.py` owns persistence; controllers own review response schemas |
| Pipeline | No scientific objects; a successful technical run is not scientific proof | `repositories/pipeline_run_repository.py` owns execution records, nodes, timestamps and token usage |

Repository-specific result types stay beside the concrete repository that returns them.
`pipeline_run_service` creates execution records from fixed node definitions and
advances them; the repository stores and reads those records. Statistics remain direct
operations on the execution values. `ObjectiveRepository` retains locked analysis
claims and publication transitions; the application selects the scientific
record read path from the returned analysis fields.

Experiment repositories obtain current reference and ownership facts inside the
publication transaction, then call the existing Finding and ComparisonGroup
objects for independent-experiment rules. Invalid support rolls back the entire
graph. Feedback review similarly retains digest and state conflicts under a row
lock while content acceptance belongs to its domain object and service.

`StoredWorkspace` contains the existing `Workspace`, record timestamps, and
the current `StoredDocument` members. Each `StoredDocument` contains a `Document`
plus its storage key, stored filename, and record timestamps. Content hashes,
preparation fingerprints, and scientific analysis versions remain document
provenance. The upload, preparation, and archive services consume these records
directly; domain objects do not format storage or HTTP dictionaries.

For example, `StoredDataset` contains the existing `Dataset` plus database record
timestamps. `Dataset` itself has no `created_at`, `updated_at`, constructor input
normalization, or HTTP encoder. Dataset creation validates names, task types,
Workspace access and public construction rules in the application service and
request schema. The PostgreSQL implementation generates and reads record
timestamps. No duplicate Dataset fields or generic conversion layer is needed.

Small HTTP models used by one route file are declared in that file. Larger
route-local families stay in the owning module (`controllers/chat/schemas.py`
and the `task_dataset_schemas.py` / `research_objective_schemas.py` files beside
their feedback and research-objective routes). Only models consumed by
multiple route files belong in `controllers/schemas/`, including the shared
Objective/Finding responses and Pipeline Run responses. Service-local results
stay beside their service, and repository projections beside their concrete
repository.
`ResearchObjective` owns scientific normalization and transitions; PostgreSQL
encodes its persisted payload, and controllers format its HTTP response.

Other timestamps are judged by their use. Chat message chronology, tool approval
time, authored evidence/review time, confirmation time and preview expiry affect
ordering, provenance or validity and remain explicit. Persisting such a value
does not make it database-only bookkeeping. Field constraints such as string
length belong at input boundaries; evidence links, disjoint supporting and
contradicting claims, immutable revision digests and valid business transitions
retain their domain checks.

Controllers use response schemas to read attributes or compose stored metadata.
Chat controllers construct typed domain objects directly from validated request
fields. The PostgreSQL Chat repository reconstructs those objects from rows and
nested JSON fields; Chat domain objects do not interpret generic mappings.
Application and persistence boundaries explicitly project selected source
contexts into their wire or storage records. Core scientific records, Source
artifacts and versioned Feedback sample content follow the same rule: external
HTTP/model/document input is parsed at its owning entry point, PostgreSQL rows
are reconstructed in the owning repository, and typed objects cross internal
application boundaries without a
dictionary round trip. The application-owned
`chat/tool_result_projection.py` preserves the stable tool-result record used
by model messages and failure digests; Chat domain objects no longer own that
serialization. Evaluation record mappings and experiment-plan mappings likewise
live beside their concrete repositories in `repositories/evaluation_repository.py`,
`repositories/finding_review_repository.py` and
`repositories/experiment_plan_repository.py`. These moves preserve existing
wire fields, persisted records and digest inputs; replacing the explicit
projections with unqualified `asdict()` can change omitted fields or defaults.
These values keep their business rules while the owning input, query and
repository methods interpret concrete formats. Do not add generic mapping
factories or storage/response encoders to new domain objects. Frozen dataclasses
preserve revision identities, but nested dictionaries are still mutable; copied
input and output payloads isolate the snapshots from caller-owned dictionaries.

Obsolete artifact-status, evidence-backbone and generic record-normalization
models have been removed. Their former definitions and exports are not retained
as compatibility paths. See the
[repository index](../../repositories/README.md) for the current
import locations.

## Concurrency And Reuse

- One queued or running `document_preparation` Pipeline Run may exist per
  Document scope.
- Different Documents may prepare concurrently; the default process-local limit
  is `10`.
- A queued or running run is reused even if a caller asks again.
- A completed preparation run is reused only when its input fingerprint still matches the
  Document bytes and all preparation-stage versions.
- Source and Profile fingerprints allow a retry or downstream version change to
  resume from the latest valid stage instead of rerunning Docling.
- Objective analysis validates every frozen fingerprint before reading Source.
  A changed or re-prepared Document makes the old analysis input stale and the
  operation fails instead of mixing versions.
- Source inspection and PaperExperiment reconstruction run independently for
  each selected Document with a process-local limit of `4`. Each successful
  analysis writes a fixed experiment revision and its explicit Objective
  selection; there is no automatic per-document Evidence checkpoint.
- A run with no recoverable experiment is a scientific abstention or failed
  technical run according to the returned contribution. Provider, parsing, and
  execution errors remain retryable.

## Restart Recovery And Scientific Versioning

Research jobs are durable execution records. Independent workers claim queued
jobs or take over expired running leases. `worker_id`, `lease_version`,
`lease_expires_at` and `heartbeat_at` belong to `pipeline_runs` and
`objective_analyses`; they are not scientific domain states. Every stage or result
write checks ownership and fixed inputs in the same transaction as publication.
A Web restart never interrupts another process's work. Lost leases cancel the
local operation and heartbeat, and late workers cannot publish.

A Profile failure preserves completed Source and remains retryable. Failed or
interrupted new analysis work never clears the previous published version.

Published analyses are immutable readable snapshots. An interrupted or failed
new analysis does not replace the published version. A retry uses the selected
Documents' current preparation fingerprints and the current scientific logic,
then atomically replaces the published version only after the complete analysis
succeeds.

PaperExperiment revisions are immutable. A later read or supplementary Source
creates a successor revision and a new analysis selection; older Findings keep
pointing at the revision they used. The retired per-document checkpoint payload
is classified by migration `20260924_0075` and is not read by runtime code.

## Related Docs

- [`persistence-model.md`](persistence-model.md)
- [`../specs/api.md`](../specs/api.md)
- [`../../application/source/README.md`](../../application/source/README.md)
- [`../../application/core/objectives/README.md`](../../application/core/objectives/README.md)
