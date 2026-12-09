# Research Work Item And Objective Contract

## Status

This is the current shared contract for research work. The old Objective
analysis snapshot, paper-coverage payload, and Finding review graph are
retired. New work is represented by a Work Item timeline and immutable
Research revisions.

## Product boundary

Lens supports a traceable comparison workflow for a real research decision.
The user admits a document scope, Discovery proposes research questions, and a
child Work Item carries one selected question through experiment reconstruction,
comparison, conclusion, and follow-up planning. A Source citation remains
attached to the fact or result that it supports.

## Domain model

```text
Workspace
  -> workspace_analysis Work Item
     -> Discovery Agent Tasks
     -> Research Objectives
     -> objective_research Work Items
        -> PaperExperiment revisions
        -> ObjectiveExperimentSelection
        -> ComparisonGroup when comparison is justified
        -> Finding or scientific abstention
        -> Follow-up Plan revision
```

A Work Item is the user-visible research identity. An Agent Task is one runtime
execution inside that timeline. Operation, ModelCall, checkpoint, and tool
result are execution facts owned by Agent Runtime. They do not become research
artifacts.

## Work Item

Identity is `work_item_id`. The record is scoped to one Workspace and stores:

- `kind`, either `workspace_analysis` or `objective_research`;
- title and current status and stage;
- the normalized document scope accepted at intake;
- optional `objective_id` and `parent_work_item_id`;
- current input and output Research revision IDs;
- associated Agent Task IDs;
- `requires_user_confirmation`, `blocked_reason`, and optimistic `revision`.

Intake accepts a title and an optional list of document IDs. An omitted or empty
list means all documents visible in the Workspace at admission. The repository
sorts and de-duplicates the list, verifies ownership and preparation readiness,
and stores the resulting scope snapshot. Admission locks the Workspace before
checking and inserting the active same-scope Work Item. A later upload does not
silently change an existing Work Item. A user can admit a new Work Item when a
new document should enter a separate analysis.

The Work Item timeline reads user messages from its timeline Conversation and
assistant output from associated Research Tasks. A Task is created for each
message or stage action. Conversation Agents and Research Agents have separate
capability registries.

## Discovery

The parent `workspace_analysis` Work Item runs Discovery over its intake scope.
The Discovery Agent can inspect Profiles, Paper Maps, and exact Sources through
registered Research capabilities. A Paper Map only helps navigation and
candidate formation. It does not prove a scientific result.

Discovery returns zero or more source-grounded candidate questions. Research
Service validates every Source relationship, creates one Research Objective and
one `objective_research` child Work Item for each valid candidate, records the
output revision links, and advances the parent Work Item in one transaction.
There is no mandatory user confirmation stage and no Objective Evidence stage.
If Discovery cannot support a candidate, it records the insufficiency and keeps
the parent Work Item at its current stage or marks it blocked.

## PaperExperiment

`PaperExperiment` is the primary paper-local scientific object. Its immutable
revision reconstructs a reported experiment and keeps every source binding
needed to audit it. A revision may include:

- study aim, study context, and reported hypothesis when the paper states them;
- material, feedstock, process, specimens, variants, controls, and fixed
  conditions;
- test methods, measurements, reported results, and within-paper comparisons;
- unresolved issues and limitations;
- `SourceReference` identities on each fact, measurement, comparison, and
  limitation.

The Agent can submit an incremental draft more than once. The runtime stores
that draft in Operation results and checkpoints. Research Service parses the
latest complete draft, verifies every Source label against the Work Item scope,
allocates `(experiment_id, experiment_version)`, and persists a new immutable
revision. A later Task creates a successor revision when more Source context is
needed. It never mutates a revision already used by a Selection or Finding.

SourceReference is provenance data, not a separate domain stage. It may be
projected as an evidence card for a reader, but it does not create an
separate objective-scoped evidence identity and does not advance a Work Item by itself.

## Selection and comparison

`ObjectiveExperimentSelection` records which PaperExperiment outcome,
measurement, or within-paper comparison answers one Research Objective. It also
records missing context, reasons, and selection status.

`ComparisonGroup` groups selections only when the material, process, specimen,
test method, and outcome axis make a comparison scientifically meaningful. It
records comparability, normalization decisions, limitations, and member roles.
A non-comparable set remains visible with an abstention reason. It is never
converted into a positive Finding by formatting or model fluency.

## Finding

A Finding is a conclusion about one research dimension, such as the effect of
laser power on porosity. It is derived from one Selection or a validated
ComparisonGroup. Its identity includes the Objective analysis version and
stores:

- factors, outcome, direction, assertion strength, attribution scope;
- synthesis status, certainty, scientific context, and limitations;
- `selection_ids` and optional `comparison_group_ids`;
- author and parent lineage when the Finding is revised.

A Finding may represent one-study evidence, agreement, conflict, a
condition-dependent conclusion, or scientific abstention. The Finding does not
store a list of `evidence_ids`. SourceReference remains reachable through the
selected experiment fields and comparison members.

## Follow-up Plan

A Research Plan is a downstream decision artifact. It can cite a Finding,
Objective, PaperExperiment, ComparisonGroup, and SourceReference. It describes
what to test next, including variables, levels, controls, measurements,
acceptance criteria, and unresolved risks. Each update creates an immutable
successor revision. Saving a plan never claims that the proposed experiment was
executed.

## Runtime handoff

The maintained HTTP boundary is:

- `POST /api/v1/workspaces/{workspace_id}/research-work-items`
- `GET /api/v1/research-work-items/{work_item_id}`
- `GET /api/v1/research-work-items/{work_item_id}/timeline`
- `GET /api/v1/research-work-items/{work_item_id}/discovery`
- `POST /api/v1/research-work-items/{work_item_id}/messages`
- `POST /api/v1/research-work-items/{work_item_id}/tasks`
- `GET /api/v1/research-work-items/{work_item_id}/tasks/{task_id}/events`

The Task event stream emits committed `message.delta`, `operation.*`,
`message.citation`, and `message.completed` events. A refresh starts from the
Task snapshot and its checkpoint revision. The final Work Item timeline reads
the persisted assistant output. Raw tool arguments, hidden reasoning, and
full checkpoint payloads stay inside Agent Runtime.

Creating a Task does not itself create a scientific revision. After completion,
Research Service validates the checkpoint output and atomically writes the
PaperExperiment, Selection, ComparisonGroup, Finding, or Plan revision it
represents, records the Work Item lineage, and advances the Work Item revision.
A technical Task failure, insufficient source support, and a valid
non-comparable result remain distinct outcomes.

## Invariants

- Every Work Item, Task, and Research revision shares one Workspace scope.
- Work Item admission uses a canonical document list and a Workspace lock for
  same-scope concurrency.
- A Research Task can only read Documents in its intake scope.
- Every scientific fact that leaves a PaperExperiment has at least one valid
  SourceReference.
- PaperExperiment revisions, Selections, ComparisonGroups, Findings, and Plans
  are immutable once accepted.
- A Finding can reference only its own analysis version's selections and groups.
- Non-comparable or insufficient material produces an explicit abstention.
- Agent Runtime state is recoverable through checkpoints and is separate from
  Research domain state.
- Historical database migrations may mention retired table names, but runtime
  repositories, APIs, prompts, and new Work Items do not read or write them.
