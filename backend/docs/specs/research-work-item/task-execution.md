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
stage, to the `reconstruct_experiments` action. After PaperExperiment revisions
are accepted, `selecting_experiments` maps to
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

For `reconstruct_experiments`, acceptance parses the accumulated
`paper_experiment_drafts`, allocates PaperExperiment identity and version, and
links the accepted revisions. The resulting Work Item stage is
`selecting_experiments`. Objective Selection and ComparisonGroup use the fixed
PaperExperiment revisions to determine the dimensions available to Finding
synthesis. For `select_objective_experiments`, the Research Agent submits a
complete Selection proposal. The completion callback resolves its local keys,
validates the fixed experiment revision, writes the formal Selection and Work
Item revision association in one transaction, then advances the Work Item to
`synthesizing_findings`.
After the Work Item reaches `synthesizing_findings`, the same Research Agent
can submit a Finding synthesis proposal. Research restores the factors,
outcome and direction from the selected PaperExperiment comparisons, validates
the proposal's Selection references, writes ComparisonGroup and Finding
records, and completes the Work Item in one transaction.

The proposal contains only the model's dimension-level judgment:
`selection_keys`, `statement`, `attribution_scope`, `synthesis_status`,
`certainty`, and `limitations`. Formal Finding IDs, Selection lineage,
factors, outcome, direction, and Work Item revisions remain Research-owned.
The existing experiment-analysis read projection and Finding UI fields remain
the display contract. This stage changes how a Finding is produced, not how an
already materialized Finding is rendered.

## Recovery and conflicts

- A resumed Task uses its original checkpoint.
- A successfully committed Operation is not executed again.
- A late result for an older Work Item revision returns `research_revision_conflict`.
- A failed, cancelled, or Research-rejected Task can be replaced only when the
  client names its exact `retry_task_id` and the Work Item revision is unchanged.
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
