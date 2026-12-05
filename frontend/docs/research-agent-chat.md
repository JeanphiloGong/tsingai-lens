# Research Agent Chat Interface

## Purpose

Workspace Assistant provides a durable conversation timeline for user questions,
Source inspection, Work Item actions and approval decisions. It does not own
Research Objective, PaperExperiment, Selection, ComparisonGroup or Finding
truth.

## Runtime ownership

- Conversation Agent owns sessions, messages, capability activity and approvals.
- Agent Runtime owns Tasks, Operations, ModelCall audits and checkpoints.
- Research owns Objective, Work Item and fixed scientific result revisions.
- Source and Document services own prepared paper content.

A user message can create a Conversation Task. A Research Work Item action
creates a Research Agent Task and exposes its committed event stream. The
browser renders progress from persisted events and reloads the final Work Item
timeline after completion.

## Browser contract

POST /api/v1/conversations
GET  /api/v1/conversations/{conversation_id}
GET  /api/v1/conversations/{conversation_id}/messages
POST /api/v1/conversations/{conversation_id}/messages
GET  /api/v1/conversations/{conversation_id}/tasks/{task_id}/transcript
GET  /api/v1/conversations/{conversation_id}/tasks/{task_id}/events
GET  /api/v1/research-work-items/{work_item_id}/timeline
POST /api/v1/research-work-items/{work_item_id}/tasks
GET  /api/v1/research-work-items/{work_item_id}/tasks/{task_id}/events

The browser keeps one Transcript state for each Task. Transcript GET and
`transcript.appended` SSE events update that state. `entry_id` removes duplicate
delivery, `sequence` orders entries inside the Task, and `operation_id` pairs a
tool request with its result. The browser shows assistant text, safe Transcript
summaries, committed citations, and final persisted output. It does not display
raw arguments, hidden reasoning, or internal revision identities.

From acceptance through completion, the Assistant row is keyed by Task ID.
Public narration and tools appear inside that row in request order. Results
update the corresponding tool in place. The process opens during execution and
folds above the saved answer on completion. Failed steps stay available in the
expanded process. The reader can toggle the fold with the keyboard or scroll
up to read earlier text while new output arrives. Reduced motion uses static
status indicators.

Expanding a tool operation shows its committed resource links and available
figure thumbnails. A table result renders its bounded Markdown excerpt once
inside the operation. A shortened excerpt has a preview notice. Reopening the
Task reads the same details from the saved Transcript.

## Research result reads

Objective pages read Objective summaries and fixed experiment-analysis
projections. PaperExperiment fields retain SourceReference values for exact
document navigation. Finding and review APIs are not part of this client
contract.

## Approval boundary

Conversation capability approvals are explicit user actions. Research Task
creation and result handoff are validated by the Research Service against the
Work Item revision, Task association and Source fingerprints. The browser does
not submit formal Research revision identities.
