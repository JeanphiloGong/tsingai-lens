# Research Work Item Task Execution

This is the target contract for Research stages that run without a
Conversation. The Work Item directly owns the stage action, while Agent Runtime
owns execution facts and recovery.

Research Tasks are executed by the Research Agent composition in
`backend/research/agent/`. It uses the generic runtime from `backend/agent_core/`
with a Research-only Registry and prompt profile. Conversation Tasks use the
separate `backend/conversation/agent/` composition and cannot access Research
stage capabilities such as experiment reconstruction or Finding synthesis.

## Task identity

```text
task_id
work_item_id
work_item_revision
workspace_id
stage
action
```

`AgentTaskRepository` resolves the Work Item's Workspace and authorizes the
authenticated user. It does not infer Research context from a Message or
create a hidden Conversation.

An `objective_research` child starts at `defining_scope`. The Research
composition maps that entry stage, and a resumed `reconstructing_experiments`
stage, to the `reconstruct_experiments` action. After the paper reviews are
accepted, `selecting_experiments` maps to
`select_objective_experiments`. The client supplies the current Work Item
revision. When replacing a failed, cancelled, or Research-rejected current-stage
attempt, it also supplies that exact `retry_task_id`. A resumed `accepted` or
`running` Task keeps its original identity and does not create another Task.

## Execution flow

1. Research Service locks the Work Item and checks its current revision and stage.
2. Agent Repository creates an accepted Task and its immutable Work Item association.
3. `AgentTaskExecution` loads the Work Item input revisions and any checkpoint.
4. Durable Runner executes Operations, ModelCalls, and registered tools.
5. Checkpoints save recoverable execution facts.
6. Research Service validates the Task output and writes the scientific revision.
7. The Work Item revision advances and selects the next stage.

Task completion alone does not complete a Research stage. The Research Service
must accept the output before advancing the Work Item.

### Review the papers

`reconstruct_experiments` checks every intake document except explicit Objective
exclusions. The last successful draft per document supplies either experiment
facts or `experiments=[]`, a screening note, completeness flag and read labels.
Contiguous pages of one Source must share its parsed version and content digest.
Reading the abstract establishes coverage of that passage only. A paper missing
its methods and results keeps `screening_complete=false`. The receiving
transaction locks the Work Item, Objective and preparations, checks the frozen
scope and source receipts, then stores revisions or a `screening_task` link.

### Select the usable facts

`select_objective_experiments` requires a `coverage` entry for each document
and an explicit `selections` array. A selected paper must supply at least one
valid selection. `excluded` records a completed check and its reason.
`incomplete` records missing material. When `screening` is null, each observation
uses the matching `experiment_key` and `measurement_key` and copies the exact
`result_text`, even for a paper with incomplete coverage. With a screening note,
cite a key from `screening.sources` as `source_label` and quote that passage.
A block ID in `source_ref` cannot stand in for a label. Each observation keeps
its sources and limitations.
The server verifies every reference and outcome before checking direct binding
and comparison readiness. It saves the accepted review and selection identities
on the active analysis. An empty selection list advances to synthesis only with
this receipt.

### Answer the question or record what is missing

`synthesize_findings` rechecks the accepted review and its sources. With zero
selections, submit `syntheses=[]`, reasons and a disposition. Any incomplete
paper requires `coverage_incomplete` with no gaps. After complete exclusion,
`insufficient_evidence` requires at least one gap grounded in reviewed documents.
Each gap explains what is missing, why it matters and what would resolve it.

With selections, cite local `selection_keys` and supply `statement`,
`attribution_scope`, `synthesis_status`, `certainty` and `limitations`. A selected
measurement without a supported comparison can yield `insufficient_confirmation`.
Research derives factors, outcome and direction from ready comparisons. The
transaction commits the [fixed analysis](../research/objective-api.md), any
ComparisonGroups and Findings, and the completed Work Item together.

## Recovery and conflicts

- A resumed Task uses its original checkpoint. `revalidate_task_id` names the
  rejected Selection attempt for [saved-draft validation](api.md).
- Only a known `research-work-item.v1` Selection draft may lack coverage. Its
  successful proposal, digest, original reads, scope, facts and outcomes must
  all be recoverable. An observation-only recovery requires explicit missing
  scope in every affected revision and unbound measurements with `result_text`
  and no `value` across the complete input. Even zero is a recorded value.
  Missing evidence of the review preserves the rejection.
- A v1 handoff that already has formal selections can resume synthesis when the
  current Work Item, accepted selection Task, fixed inputs and source receipts
  agree. Verify a saved v1 synthesis against the digest of its original
  `syntheses` payload. Never infer zero selections from a missing v1 review.
- A successfully committed Operation is not executed again.
- A late result for an older Work Item revision returns `research_revision_conflict`.
- A failed, cancelled, or Research-rejected Task can be replaced only when the
  client names its exact `retry_task_id` and the Work Item revision is unchanged.
- If an explicit screening retry needs a new analysis version, the same
  transaction closes its own active, unpublished `running / selection_ready`
  version as `failed` with `research_analysis_superseded`. Keep the original
  inputs, prior Task ID and replacement version for audit. Reusing a compatible
  version, revalidating a draft or rolling back admission leaves the earlier
  version in place. Supersession has no scientific disposition.
- An old retry button or a retry for another Work Item attempt returns
  `research_revision_conflict`.
- A technical failure records Task error and checkpoint state while leaving the
  Work Item at its current stage.
- An insufficient comparison records a Research abstention and does not become a Task
  technical failure.

Research Tasks do not create Conversation assistant Messages. They still persist
assistant outputs associated with `task_id` and `work_item_id`, alongside their
Operation and Tool Result trace. Their model context comes from the Work Item
inputs, Research revisions, and checkpoint. ModelCall audit rows use
`work_item_id` when `session_id` is absent.

The Research Agent normally sends the full Operation history to the model. When
Agent Runtime requests compaction, Research shortens earlier successful calls.
For a paper read, it keeps the original request, source location and pagination
parameters so the researcher can reopen the passage. The most recent Operation
and any failed or pending calls keep their full results. Recovery and evidence
checks use the original records in the Task checkpoint.

## Timeline projection

The Work Item timeline reads user Messages from its timeline Conversation and
assistant output messages from the associated Task checkpoints. It de-duplicates
by `message_id` and orders the combined read model by creation time. A live
assistant response is shown through `message.delta`; after refresh, the
checkpoint projection supplies the committed output. This projection does not
create a second Conversation message or advance a Research revision. Research
Service still validates a Task result before accepting a scientific revision.
