# AGENTS.md (Backend Rules: TsingAI-Lens)

## Overview

These rules apply to work under `backend/`. Follow the repository root
`AGENTS.md` first, then apply this file for backend-specific boundaries,
approval gates, and verification rules.

- Module purpose:
  own collection ingestion, indexing orchestration, artifact generation,
  protocol extraction, persistence seams, and the browser-facing API contract.
- Default focus:
  preserve the Lens v1 evidence/comparison backbone and the explicit backend
  split across `goal/`, `source/`, `core/`, and `derived/`.
- Primary authorities:
  `backend/README.md`, `backend/docs/specs/api.md`,
  `backend/docs/architecture/overview.md`, and local node `README.md` files.

## Core Principles

- Keep backend ownership explicit across each module's `controllers/`,
  `application/`, `repositories/`, and `domain/` packages. Shared HTTP
  adapters live under `http_api/`, model configuration lives under
  `model_connections/`, and infrastructure remains under `infra/`.
- Before changing domain or workflow logic, model the complete real scenario at
  the affected scope and derive backend responsibilities, dependencies, states,
  and outputs from it.
- Keep technical execution concepts separate from domain concepts. Retries,
  tokens, transport payloads, and persistence mechanics must not masquerade as
  the real process the backend represents.
- Preserve `/api/*` and `/api/v1/*` behavior unless the human explicitly
  approves a contract change.
- Keep protocol as a conditional downstream branch, not the primary product
  center.
- Prefer direct changes to the owning implementation over indirection.
- Treat persisted collection state and generated artifacts as high-risk data.

## Domain Philosophies (Master-Level)

### Backend Contract Safety

- Goal:
  keep the backend a stable source of truth for collection workflows and
  browser integration.
- Constraints:
  route semantics, response shapes, task states, and artifact contracts are
  high-risk surfaces.
- Evidence:
  `backend/docs/specs/api.md`, controller schemas, and integration tests stay
  aligned.
- Failure cost:
  broken frontend behavior, stale docs, and hard-to-trace regressions.
- Tradeoffs:
  prefer correctness and explicit ownership over convenience abstractions.
- Non-negotiables:
  no breaking contract change without explicit approval.

### Reality-Mapped Backend Logic

Use the root worked example as the reference pattern: first reconstruct the
complete real scenario, then derive backend models, responsibilities,
dependencies, states, prompts, and verification from it.

- Goal:
  make backend behavior an explicit implementation of the root
  `Core Logic Reference: Real-World Chain` rather than an accidental sequence
  of service calls.
- Domain mapping:
  every domain model represents a real object, observation, decision, or state;
  every field has a real meaning; every state transition corresponds to an
  event or decision in the reference scenario.
- Responsibility mapping:
  each application service or pipeline node owns one coherent real-world
  responsibility or one clearly technical execution responsibility. Split code
  when one component combines unrelated real responsibilities; do not split a
  single real decision merely to match storage, prompt, or framework boundaries.
- Dependency mapping:
  node and service dependencies express real prerequisites. Configuration may
  select a valid scenario or execution mode, but it may not create an ordering
  that contradicts the real process.
- Model mapping:
  an LLM prompt performs one identifiable judgment or extraction step from the
  scenario and receives only information legitimately available at that point.
  Deterministic code owns identity, provenance, invariants, and state changes.
- State mapping:
  preserve the distinction between real domain outcomes and technical runtime
  outcomes. A domain absence, uncertainty, conflict, or abstention is not a
  timeout, parse failure, retry, or provider error.
- Verification:
  test the complete affected scenario from real input through intermediate
  states to the user- or downstream-visible result, including at least one
  alternate or failure path. Unit and schema tests supplement but do not replace
  this chain test.
- Non-negotiables:
  do not justify behavior solely because an existing class, endpoint, prompt,
  table, or node already works that way. If it cannot be mapped coherently to
  the real scenario, it is misplaced, incomplete, or incorrectly modeled.

### Data and Runtime State

- Goal:
  protect collection state, generated artifacts, and local runtime data from
  accidental corruption.
- Constraints:
  `backend/data/**` mixes committed structure and local stateful content.
- Evidence:
  data-path edits are deliberate, scoped, and human-approved when destructive.
- Failure cost:
  data loss, invalid local runs, and irreproducible debugging.
- Tradeoffs:
  move slower on data-path changes than on pure code refactors.
- Non-negotiables:
  do not mass rewrite or delete `backend/data/**` without explicit approval.

### Backend Docs and Operations

- Goal:
  keep backend docs, runbooks, and local entry pages aligned with behavior.
- Constraints:
  formal backend docs live under `backend/docs/`; node-local ownership lives in
  nearby `README.md` files.
- Evidence:
  changed contract or operational behavior updates the owning backend docs in
  the same task.
- Failure cost:
  drift between code, runbooks, and API expectations.
- Tradeoffs:
  prefer smaller code+doc updates over large undocumented code-only changes.
- Non-negotiables:
  no silent backend behavior change that leaves the owning docs stale.

## Product & Module Standards

- The backend should keep the Lens v1 backbone order
  `document_profiles -> paper facts family -> comparison_rows /
  evidence_cards -> protocol branch`.
- Treat that backbone as a product boundary, not as proof that a particular
  domain flow is correct. Each concrete implementation still derives its inner
  logic and ordering from the complete real scenario it represents.
- Collection-facing behavior should stay explicit through the owning module
  controllers under `document/controllers/`, `workspace/controllers/`,
  `research/controllers/`, and `conversation/controllers/`. Shared
  authentication, response envelopes, and exception handling live under
  `http_api/`. Model administration belongs under `model_connections/`.
  Agent training-data routes belong under `agent_training_data/controllers/`.
- `backend/docs/specs/api.md` is the backend API authority for frontend
  integration.
- Source runtime should remain under `infra/source/*`. PostgreSQL queries and
  storage mappings belong under each module's `repositories/`; connections, ORM records,
  migrations, and file storage remain under `infra/persistence/`.
- Node-local `README.md` files define local purpose and navigation for owned
  backend seams.

### Model and Repository Ownership

Make ownership apparent from the file a developer opens. Clear module boundaries
and beginner-readable code are valid design goals even without a runtime bug or
performance problem. Separate models by responsibility, not by creating a copy
for every layer.

- Domain models belong in `domain/` and express business objects, meaningful
  state, invariants, and state transitions. They must not depend on SQLAlchemy,
  Pydantic, HTTP models, or infrastructure implementations. Application services
  continue to orchestrate use cases.
- Place each concrete PostgreSQL repository in
  `<module>/repositories/<name>_repository.py`, alongside that module's
  `application/` package. Define its
  dedicated input and result types in that same file, next to the queries and
  mappings that consume or return them. Do not collect unrelated repository
  result types in a shared `models.py` or place them in `domain/` merely because
  several callers use them.
- Application callers import concrete repositories and their result types
  directly from the owning repository file. Do not maintain separate database
  repository Protocols, alternative runtime stores, or compatibility imports.
  Existing isolated test doubles belong only under `tests/`.
- SQLAlchemy mapped classes use the `ORM` suffix. Domain objects and repository
  query results keep their own names; `Base` remains the declarative base.
- Repositories may depend on domain objects and persistence infrastructure;
  they must not import application services or controllers. Domain objects must
  not depend on repositories. Connections, ORM records, migrations, shared
  transactions, and file storage remain in `infra/persistence/`. ORM records and
  database session state must not escape through repository results. Explicit
  `AsyncSession` arguments may coordinate writes in one shared transaction.
  Repository results must not depend on HTTP response models or transport
  envelopes.
- HTTP request and response models belong at the controller boundary. Controllers
  translate application or repository results into the public HTTP contract;
  repositories do not construct API responses.
- Returning a domain object directly is valid when it already expresses the
  result. Introduce a named repository result only when query projections or
  persistence metadata require one. Do not manufacture `StoredX` wrappers or
  duplicate domain, repository, ORM, and API models solely for symmetry.
- When a repository result includes a domain object, declare a field of that
  domain type and add only the repository-specific fields. Reuse the domain
  model rather than repeating its fields or converting an existing instance to
  a dictionary and back merely to include it in the result.
- Judge fields by meaning, not by whether they are persisted. Source identities,
  Evidence provenance, analysis versions, and scientifically meaningful
  timestamps can belong to the domain. Database-only keys and bookkeeping do
  not become domain concepts simply because a table contains them.

Apply this convention incrementally within explicitly requested work. It does
not authorize a bulk migration, new layers, or compatibility forwarding. Pure
ownership moves must preserve scientific behavior, persisted formats,
serialization used in fingerprints, API shapes, authorization, retries, and
concurrency. Update direct callers and remove obsolete definitions and imports
within the approved scope.

Review check: can a new developer find a repository's queries, storage mappings,
and dedicated result types in one file, then identify the domain rules and HTTP
conversion without tracing unrelated layers?

#### Example: Reuse a Domain Model in a Repository Result

A researcher opens a saved question about how laser power affects Ti-6Al-4V
porosity. `ResearchObjective` in `research/domain/objective.py` already owns
the question, material scope, variables, outcomes, and business rules. A caller
also needs the record timestamps, so the repository result references that
domain model directly and adds only those timestamps.

Keep this result definition beside the concrete repository. The relevant
excerpt is:

```python
# research/repositories/objective_repository.py
from dataclasses import dataclass
from datetime import datetime

from research.domain.objective import ResearchObjective


@dataclass(frozen=True)
class StoredObjective:
    objective: ResearchObjective
    created_at: datetime | None = None
    updated_at: datetime | None = None
```

`objective: ResearchObjective` is a field type declaration: the result contains
a domain object, not a second definition of its fields. `StoredObjective` owns
the additional record metadata; `ResearchObjective` keeps its domain rules.
When no extra metadata or projection is needed, return the domain object itself.

Defining this relationship needs no conversion helper or serialization layer.
Database decoding stays in the repository implementation, and HTTP formatting
stays at the controller boundary; neither belongs in this result definition.

### Direct Calls and Temporary Operation Data

- A controller may call a concrete repository directly for a simple query when
  authentication and required user or collection scope are enforced. Do not add
  a service method that only forwards the same arguments and result to satisfy
  a layer diagram. Use an application operation when it owns business decisions,
  authorization beyond the query scope, transactions, or multiple effects.
- Prefer explicit method parameters and local variables for temporary call
  data. Do not add an Input, Outcome, Command, DTO, or Record dataclass merely to
  pass fields to the next method. A separate type remains appropriate for real
  invariants, a distinct contract, a useful query projection, or an independent
  lifecycle; persistence alone does not decide whether a model is needed.
- Keep a needed model beside the implementation that owns its meaning. Sharing
  a type across callers does not by itself require a new `models.py`,
  `contracts.py`, mapper, or model layer. Identify its owner and actual consumers
  before extracting it, and follow the ownership rules above for domain,
  repository, and HTTP models.
- Model clients may implement an application-owned model contract. They should
  not import repository-only input or result types merely to pass configuration
  or report audit events. The caller reads configuration and supplies the
  required fields or SDK client; the application observer constructs persisted
  audit records. For Chat audit, keep `ChatModelCall` in `chat_repository.py`
  and pass fields directly through `start(...)` and `finish(...)`, without
  recreating `ModelCallInput` or `ModelCallOutcome`.
- Do not introduce a Protocol or base class solely to replace a removed transfer
  model. Retain an existing callback or a small behavior contract when an actual
  caller requires it; do not duplicate its arguments in another data object.
- Name helpers for their actual operation and effects. Use the existing
  constructor when it already creates the required object. A `from_*` or
  `for_*` name is acceptable when its behavior is clear, but do not hide
  repository reads, credential resolution, and client creation behind a vague
  conversion name or a factory that merely forwards to the constructor.
- When simplifying a call chain, update its real callers, test doubles, imports,
  and exports together. Preserve persisted formats, request digests, status and
  error semantics, cancellation, and completion idempotency; verify the affected
  path rather than keeping compatibility forwarding or obsolete models.

## 12 Golden Rules (Why / How / Check)

1. Keep handlers thin and ownership clear.
   Why: controller code is the public route boundary, not the business layer.
   How: keep orchestration in handlers and move behavior into owning backend
   modules.
   Check: controllers do not absorb domain logic that belongs elsewhere.

2. Preserve the explicit layer split.
   Why: this backend relies on readable ownership across
   `http_api`, module `controllers/application/repositories/domain`, and
   `infra`.
   How: add logic to the owning layer and keep dependencies directional.
   Check: no new cross-layer shortcut bypasses the intended seam.

3. Treat API contracts as approval-gated.
   Why: frontend behavior and docs depend on stable backend contracts.
   How: ask before changing endpoint semantics, response schema, or public task
   states.
   Check: contract changes are explicitly approved and documented.

4. Keep artifact semantics honest.
   Why: Lens value depends on traceable artifact meaning, not just file
   presence.
   How: preserve real semantics for document profiles, evidence cards,
   comparison rows, and protocol artifacts.
   Check: names, readiness states, payload fields, ownership, and transitions
   match both the owning docs and the real object or decision they represent.

5. Do not add compatibility layers by default.
   Why: backend cleanup slows down when old interfaces linger behind wrappers.
   How: update the real implementation and direct callers instead.
   Check: no shim, bridge, facade, wrapper, or dual-path logic remains without
   approval.

6. Protect `backend/data/**`.
   Why: local collection data, tasks, logs, and vector-store state are easy to
   damage.
   How: treat destructive or bulk data-path changes as approval-gated.
   Check: data rewrites only happen when the human explicitly asked for them.

7. Keep docs and code in sync.
   Why: stale backend docs create contract drift.
   How: update `backend/docs/` or local `README.md` files when behavior or
   ownership changes.
   Check: the owning doc path changed in the same task, or the final report
   explains why it did not.

8. Prefer targeted verification.
   Why: backend checks can be expensive, but untouched surfaces should not
   block focused work.
   How: run the smallest relevant backend verification for the changed surface.
   Also run the affected behavior through its complete real-world scenario at
   the smallest useful scope.
   Check: the final report names the command, scenario, intermediate states,
   final outcome, and alternate or failure path, or says `not run` with a real
   blocker.

9. Keep error semantics explicit.
   Why: collection workflows need diagnosable failures and recoverable client
   behavior.
   How: return meaningful status and structured failure information at trust
   boundaries. Keep domain outcomes distinct from technical execution failures.
   Check: changed failure paths stay interpretable in tests, code, or docs and
   map to a real event or decision in the reference scenario.

10. Avoid hidden persistence coupling.
    Why: persistence changes can silently break artifact readers and task flows.
    How: keep storage shape changes scoped and visible in the owning seam.
    Check: data-shape changes are reflected in the owning repositories, schemas,
    or docs.

11. Do not hand-edit generated or environment paths.
    Why: `.venv`, caches, and generated artifacts are not stable source files.
    How: edit owned source under `backend/` instead of generated outputs.
    Check: changes stay out of `.venv`, `__pycache__`, and other generated
    paths.

12. Clean up backend drift before finishing.
    Why: obsolete helpers and stale docs make later backend work harder.
    How: remove dead code, stale imports, redundant branches, and broken local
    links caused by the task.
    Check: the final report names the cleanup performed.

## Scope Boundaries

### Default-safe work

- Scoped edits under module-owned `controllers/`, `application/`,
  `repositories/`, and `domain/` packages, shared `backend/http_api/`,
  `backend/model_connections/`, `backend/infra/`, `backend/docs/`, and
  `backend/tests/` when directly requested.
- Targeted updates to backend node-local `README.md` files and backend runbooks.
- Local cleanup required to complete an approved backend task.

### Approval-gated work

- Breaking route, schema, artifact, or task-state changes.
- Bulk or destructive changes under `backend/data/**`.
- Toolchain, dependency, Dockerfile, or release-path changes from the backend
  side.
- Cross-cutting refactors that change both backend contracts and other modules
  without an explicit request.

## Permission Model

- Safe to execute:
  scoped backend implementation, test, and doc changes within one owned seam.
- Ask before proceeding:
  when the change affects public contracts, runtime data, or multiple backend
  seams with unclear ownership.
- Stop and escalate:
  when the task needs a compatibility layer, a breaking contract change, or a
  destructive data rewrite.

## Execution Rules

- Read the owning backend README or formal doc before changing a backend seam
  you have not just touched.
- When changing governed docs or node-local backend `README.md`, run
  `python3 ../scripts/check_docs_governance.py` from `backend/` or the
  equivalent root command.
- When changing backend Python code, run the smallest relevant verification
  available from `backend/`, usually targeted `pytest` via `uv run` or
  `./.venv/bin/python -m pytest`, or another scoped check.
- If the backend environment or dependencies block verification, report
  `not run` and name the blocker precisely.

## Quality Bar

- Backend diffs must preserve ownership clarity and contract readability.
- Docs, schemas, and tests should move with real backend behavior when the task
  changes them.
- Non-trivial backend behavior must map coherently from a complete real scenario
  to domain concepts, responsibilities, dependencies, states, and outputs.
- A green parser, HTTP response, pipeline status, or mocked test is useful
  operational evidence but is insufficient proof that the real chain is modeled
  correctly.
- Final reports must state whether any new abstraction was added, whether it is
  temporary or permanent, and what cleanup was performed.

## Decision & Accountability

- `backend/docs/specs/api.md` owns the backend HTTP contract.
- `backend/docs/` owns formal backend architecture, plans, and runbooks.
- Local backend `README.md` files own local purpose and navigation.
- If a backend change overlaps root shared docs, update the owning shared doc
  path instead of creating a second authority.

## Risks & Open Questions

- `backend/data/**` still mixes committed structure and runtime local state, so
  destructive changes should remain approval-gated.
- The repository does not name individual backend approvers in-repo, so risky
  approval defaults to the active human operator.
