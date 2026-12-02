# Research Work Item Task Execution

This is the target contract for Research stages that run without a
Conversation. The Work Item directly owns the stage action, while Agent Runtime
owns execution facts and recovery.

Research Tasks are executed by the Research Agent composition in
`backend/research/agent/`. It uses the generic runtime from `backend/agent_core/`
with a Research-only Registry and prompt profile. Conversation Tasks use the
separate `backend/conversation/agent/` composition and cannot access Research
stage capabilities such as experiment or Evidence extraction.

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
links the accepted revisions. For `validate_evidence`, acceptance parses every
successful `propose_evidence_extraction` Operation, keeps only complete Source
reads inside the Work Item document snapshot, and checks the current
preparation fingerprint before constructing `ObjectiveEvidence`. The existing
Objective Analysis payload stores the Evidence records. Both the Research
revision and the Work Item lineage update commit in one PostgreSQL transaction.
An empty or invalid Evidence result leaves the Work Item blocked at
`validating_evidence` with its checkpoint and unresolved issues available for
the next Task.

## Recovery and conflicts

- A resumed Task uses its original checkpoint.
- A successfully committed Operation is not executed again.
- A late result for an older Work Item revision returns `research_revision_conflict`.
- A technical failure records Task error and checkpoint state while leaving the
  Work Item at its current stage.
- Insufficient Evidence records a Research blocker and does not become a Task
  technical failure.

Research Tasks do not create Conversation assistant Messages. They still persist
assistant outputs associated with `task_id` and `work_item_id`, alongside their
Operation and Tool Result trace. Their model context comes from the Work Item
inputs, Research revisions, and checkpoint. ModelCall audit rows use
`work_item_id` when `session_id` is absent.

## Timeline projection

The Work Item timeline reads user Messages from its timeline Conversation and
assistant output messages from the associated Task checkpoints. It de-duplicates
by `message_id` and orders the combined read model by creation time. A live
assistant response is shown through `message.delta`; after refresh, the
checkpoint projection supplies the committed output. This projection does not
create a second Conversation message or advance a Research revision. Research
Service still validates a Task result before accepting a scientific revision.
