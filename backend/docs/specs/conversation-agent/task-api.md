# Task API

This document defines one Agent execution's state, parallel answers, SSE,
stopping, recovery, and Operation approval. It replaces the old
`response-api.md`. Execution identity is always `task_id`.

The request `request_id` is used only for log and trace correlation. It does not
create or look up a `task_id` and is not a database unique key. Every accepted
logical execution receives a new `task_id` from the server.

## 1. Read a Task

### `GET /api/v1/conversations/{conversation_id}/tasks/{task_id}`

Return the current Task state and recovery information, including the ID of the
Operation waiting for approval. ModelCall records are available to internal audit
consumers.

```json
{
  "task_id":"task_07",
  "conversation_id":"conv_01",
  "trigger_message_id":"msg_07",
  "final_message_id":null,
  "status":"approval_required",
  "permission_mode":"confirm",
  "permission_revision":3,
  "checkpoint_revision":4,
  "execution_plan": {
    "plan_id":"plan_01",
    "plan_version":2,
    "status":"resource_limited",
    "steps":[
      {"step_id":"compare","action":"Compare the saved Sources","status":"in_progress"}
    ]
  },
  "active_operation_id":"op_03",
  "active_operation":{
    "operation_id":"op_03",
    "task_id":"task_07",
    "name":"write_result",
    "arguments":{},
    "arguments_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "decision_basis":"scope_grant",
    "effective_permission_mode":"confirm",
    "authorization_revision":3,
    "status":"approval_required"
  },
  "started_at":"2026-11-19T02:16:00Z",
  "updated_at":"2026-11-19T02:16:08Z"
}
```

The optional `execution_plan` is `null` when no valid plan has been committed. When present, it contains only `plan_id`, `plan_version`, `status`, `steps`, and optional researcher-facing `request`, `model_status`, `explanation`, and `blocking_reason` strings. `plan_id` and each `step_id` are limited to 128 characters, `action` to 240 characters, optional strings to 512 characters, and `steps` to 32 unique entries with at most one `in_progress` entry. `plan_version` is a positive integer no larger than `2^53-1`. Invalid or inconsistent historical checkpoint candidates are omitted and an older valid candidate may be used. The same projection is used by Task detail, Task list, and the initial SSE snapshot. Extra checkpoint and provider fields are never returned.

The Conversation and Research Agents expose `update_execution_plan` as a runtime-owned, approval-free capability. Its validated result is committed as an Operation through the normal Task checkpoint path. The runtime rejects a successful update that changes `plan_id` or does not increase `plan_version` within the Task. The Task repository then derives the latest successful plan and returns only its bounded public projection. This keeps execution state separate from scientific Evidence and excludes provider payloads and hidden reasoning.

### `GET /api/v1/conversations/{conversation_id}/tasks`

List Tasks in the current Conversation. The endpoint supports `status`, `limit`,
and `offset` query parameters. A recovery page can request only `running`,
`approval_required`, and `interrupted` Tasks.

### `GET /api/v1/conversations/{conversation_id}/tasks/{task_id}/transcript`

Read the safe, committed execution projection for one Task. The endpoint accepts
`after_revision` and returns entries whose `checkpoint_revision` is greater than that
value, ordered by the Task-local `sequence`. The response includes the policy snapshot
from Task acceptance, even when the entry list is empty. Operation entries carry
their saved decision basis, effective mode and authorization revision. Historical
Operations can have null mode and revision. Live `transcript.appended` entries
carry the same Operation evidence.

```json
{
  "task_id":"task_07",
  "permission_mode":"confirm",
  "permission_revision":3,
  "checkpoint_revision":5,
  "items":[
    {
      "entry_id":"entry_01",
      "task_id":"task_07",
      "sequence":2,
      "checkpoint_revision":3,
      "kind":"tool_use",
      "model_turn_id":"turn_01",
      "operation_id":"op_03",
      "tool_call_id":"call_03",
      "tool_name":"read_source",
      "decision_basis":"scope_grant",
      "effective_permission_mode":"confirm",
      "authorization_revision":3,
      "text":null,
      "summary":null,
      "safe_input":null,
      "safe_output":null,
      "output_truncated":null,
      "artifacts":[],
      "message_id":null
    }
  ]
}
```

`arguments`, complete Operation results, provider requests, and hidden reasoning are not
part of this response. `artifacts` is a bounded safe list. Each item contains an opaque
`artifact_id`, a `kind` (`source`, `table`, `figure`, `image`, or `text`), a display title,
optional summary, an optional workspace `href`, optional `image_url` and `alt`, and optional
page, heading, and caption metadata. A successful `inspect_table` result uses
`kind: "table"` and links to the Source in the reader. For a figure with a
stored image, `read_source` returns the reader link in `href` and the figure
image endpoint in `image_url`. Reading the transcript never starts execution.

## 2. SSE Output

### `GET /api/v1/conversations/{conversation_id}/tasks/{task_id}/events`

Return Task snapshots and incremental events as `text/event-stream`. The
`after_revision` query parameter only controls whether the current Task snapshot
is emitted. Historical Transcript entries are read through the Transcript GET
endpoint. After the stream is opened, newly committed entries arrive as
`transcript.appended` events. A terminal Task closes after its snapshot, while an
active Task continues with events committed during the connection.

Example events:

```text
event: task.snapshot
data: {"task_id":"task_07","checkpoint_revision":4,"status":"running","permission_mode":"confirm","permission_revision":3,"execution_plan":{"plan_id":"plan_01","plan_version":2,"status":"in_progress","steps":[{"step_id":"compare","action":"Compare the saved Sources","status":"in_progress"}]},"operations":[{"operation_id":"op_03","name":"write_result","status":"approval_required","decision_basis":"scope_grant","effective_permission_mode":"confirm","authorization_revision":3}]}

event: message.delta
data: {"task_id":"task_07","message_id":"msg_09","content":"Reading the file"}

event: operation.completed
data: {"task_id":"task_07","operation_id":"op_03","status":"succeeded","decision_basis":"scope_grant","effective_permission_mode":"confirm","authorization_revision":3}

event: transcript.appended
data: {"task_id":"task_07","sequence":3,"checkpoint_revision":5,"entry":{"kind":"tool_result","operation_id":"op_03","summary":"Read Methods","artifacts":[]}}

event: message.completed
data: {"task_id":"task_07","final_message_id":"msg_10"}
```

The client starts a Transcript GET when the SSE reader is ready and merges its
result with `transcript.appended` events by `entry_id`. The GET and SSE calls may
cross in flight, so the client keeps the union and orders entries by their Task
`sequence`. Events are routed by `task_id`. `checkpoint_revision` is the
reconnect cursor and is not a display field. `permission_revision` identifies
the Workspace policy snapshot and is not a transport sequence number. The
snapshot and Operation entries expose the same authorization evidence used by
the server.

## 3. Stop a Task

### `POST /api/v1/conversations/{conversation_id}/tasks/{task_id}/stop`

Request body:

```json
{"request_id":"00000000-0000-4000-8000-000000000003"}
```

The stop request first changes the Task to `interrupted`. Direct execution observes
this state at the next checkpoint boundary and ends. A response state of
`interrupted` or `cancelled` indicates that execution has ended.

## 4. Resume a Task

### `POST /api/v1/conversations/{conversation_id}/tasks/{task_id}/resume`

Use this after a process interruption, network disconnect, or reopening the page.
After submitting the resume request, the caller invokes `AgentTaskExecution.run_task()`
again with the original `task_id` and latest `checkpoint_revision`.

Request body:

```json
{
  "request_id":"00000000-0000-4000-8000-000000000004",
  "expected_checkpoint_revision":4
}
```

Use the Operation decision endpoint below to resume an approval-waiting Task. An
explicit user regeneration creates a new Task and does not use this endpoint.

## 5. Operation Approval

### `POST /api/v1/conversations/{conversation_id}/tasks/{task_id}/operations/{operation_id}/decision`

Request body:

```json
{
  "decision":"approved",
  "arguments_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "request_id":"00000000-0000-4000-8000-000000000005"
}
```

`decision` is `approved` or `rejected`. The server must validate all of the
following:

- The Operation belongs to the Task and Conversation in the path.
- The current Operation state accepts a decision.
- `arguments_digest` exactly matches the parameters awaiting approval.
- The current user has the permission required by the Operation.

After approval, the caller continues the original Task. After rejection, the
Operation enters `rejected`, and the Task follows its execution plan into continued
answering, failure, or a request for user input.

## 6. Operation States

```text
requested
  -> approval_required
  -> approved
  -> running
  -> succeeded / failed / needs_reconciliation
```

One `operation_id` can have multiple physical execution attempts. When an external
side effect is uncertain, the Operation must enter `needs_reconciliation` before it
can be considered for another execution.

## 7. Task States and Errors

| State | Description |
| --- | --- |
| `accepted` | The Task is persisted and has not started execution |
| `running` | `AgentTaskExecution` is executing the Task |
| `approval_required` | Waiting for the user to decide an Operation |
| `completed` | A final answer has been produced |
| `failed` | An unrecoverable error occurred |
| `interrupted` | Stopped or interrupted by the process and still resumable |
| `cancelled` | Explicitly cancelled and cannot continue the original execution |

Transient model transport failures are retried up to five times by Agent Task
execution before the Task enters `failed`. This retry boundary covers
connection, timeout, rate-limit, and provider 5xx failures when no partial
answer has been streamed. It does not repeat a committed Operation or retry a
domain result such as an unavailable Paper Map.

Error responses use a common envelope:

```json
{
  "code": 409,
  "message":"operation result is unknown",
  "data":null,
  "meta":{"error_code":"operation_needs_reconciliation"}
}
```

## 8. Parallel Execution Rules

- One user Message can have multiple Tasks, for example after multiple retries.
- Each Task uses an independent `task_id`, checkpoint, and execution lock.
- Incremental output from one Task cannot be written to another Task's message path.
- The client saves the Conversation's current selection through the active-path endpoint.
- Task completion order does not determine the version currently shown to the user.
