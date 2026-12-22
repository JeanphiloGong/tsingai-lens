# Backend Local Development and Operations

## Environment Setup

```bash
cd backend
uv venv .venv
source .venv/bin/activate
uv sync
```

## Required Runtime Variables

Web startup also requires `USER_RPC_TARGET`, `USER_RPC_CA`, `USER_RPC_CERT` and
`USER_RPC_KEY` for the sibling user-service mTLS connection. The user-service
[local development instructions](../../../user-service/README.md#v4-mtls-and-lens-integration)
describe certificate preparation and matching server/client variables. Browser
account traffic uses same-origin `/user-api/v1/*`; research traffic remains on
`/api/v1/*`. Lens resolves each session remotely and keeps resource ownership
checks; there is no local-auth fallback.

Migration `20261104_0099` removes local identity tables and is irreversible.
Use a fresh database for V4 development. Existing databases require stopped
writes, backup/restore verification and verified account import before the
later upgrade/cutover procedure; do not apply it to existing data as a learning
step.

Web startup also requires the 32-byte file identified by `LENS_MODEL_KEY_FILE`.
See [model credential operations](model-key-operations.md) for provisioning,
legacy key import, and recovery.

Set the PostgreSQL URL before any backend command that constructs persistence:

```bash
export LENS_DATABASE_URL='postgresql+psycopg://lens:<password>@localhost:5432/lens-postgres-dev'
```

The URL is required, must use the `postgresql+psycopg` dialect, and must name a
database. The backend constructs it with SQLAlchemy `create_async_engine`,
which selects psycopg's async implementation for this URL. Keep credentials in
`backend/.env` or the shell; never commit them.

Connection pool settings are optional:

```bash
export LENS_DATABASE_POOL_SIZE=10
export LENS_DATABASE_MAX_OVERFLOW=10
export LENS_DATABASE_POOL_TIMEOUT=30
```

These defaults allow up to 20 connections per backend process: 10 retained
connections and 10 temporary overflow connections. Connections open on demand;
the pool is not preallocated. The timeout is the number of seconds a request
waits for a pool slot, not a SQL query timeout. Pool size must be positive,
overflow must be nonnegative, and timeout must be finite and positive. Invalid
settings fail startup rather than enabling an unbounded pool.

Budget connections across all backend processes and replicas, including overlap
during deployment: `process_count * (pool_size + max_overflow)`, plus migrations,
other database clients, and PostgreSQL reserved connections, must fit the
server's `max_connections`. Check `SHOW max_connections` before increasing
production settings. A larger pool does not replace bounded preparation and
polling concurrency or fix slow queries. Apply changes by restarting the
backend after deployment; existing processes retain their engine configuration.

Set backend LLM runtime options before local runs that invoke model-backed
features:

```bash
export LLM_REASONING_EFFORT=none
export CORE_LLM_EXTRACTION_MODE=json_text
export CORE_EXTRACTION_MAX_CONCURRENCY=4
export LENS_AGENT_MAX_TURN_SECONDS=0
export LENS_AGENT_MAX_TOOL_CALLS=96
export LENS_AGENT_MAX_MODEL_TOKENS=0
export LENS_AGENT_NO_PROGRESS_LIMIT=2
export LENS_AGENT_EMERGENCY_MAX_CYCLES=64
export LENS_AGENT_MAX_MODEL_RETRIES=5
export LENS_AGENT_MAX_REQUEST_SECONDS=0
export LENS_AGENT_CONTEXT_TOKENS=200000
export LENS_AGENT_MAX_PARALLEL_READS=4
export LENS_AGENT_MAX_MODEL_OUTPUT_TOKENS=16384
export LENS_AGENT_MAX_FINALIZATION_SECONDS=0
export LENS_AGENT_MAX_FINALIZATION_OUTPUT_TOKENS=8192
export LLM_REQUEST_TIMEOUT_SECONDS=180
export LLM_MAX_RETRIES=2
```

`CORE_EXTRACTION_MAX_CONCURRENCY` is optional. When unset, Core extraction uses
`4`.
The backend schedules document preparation and Objective discovery in process.
Objective analysis runs through Research Work Item Tasks. The training data
worker is a separate process.

PDF preparation uses Docling's layout and table models. An installation without
access to Hugging Face needs a pre-populated cache for the deployed Docling
version. On a connected staging system, prepare a synthetic PDF with the same
backend dependencies. Verify the downloaded model revisions and weights, then
mount the two repository caches `models--docling-project--docling-layout-heron`
and `models--docling-project--docling-models` under `$HF_HOME/hub` read-only.
Preserve `refs`, `snapshots`, `blobs` and their relative links. Keep credentials
and the rest of the staging user's cache out of this mount. Set `HF_HOME` to
its absolute path in the backend and `HF_HUB_OFFLINE=1` before startup.

Check with a new test workspace and a text-bearing PDF. Verify preparation
advances past `source_parsing`, the profile is ready, and a known passage is
readable. A failure at 5% with a Hugging Face connection error calls for a
cache check. Retry only the chosen document after restoring the missing models.
Refreshing a historical profile may reparse the file and change Source references.
Keep a recovery copy and review affected research inputs before refreshing.

`CORE_LLM_EXTRACTION_MODE` is optional. Supported values are `json_text` and
`provider_parse`. When unset, Core extraction uses `json_text`.
`LLM_REASONING_EFFORT` is optional and applies to both Core extraction and Chat,
including streamed Chat responses. Set it to a value supported by the model
provider, such as `none`, when a reasoning model must reserve its bounded
completion budget for structured output. When unset, the provider default is
used. A Chat request must not silently ignore this operator setting.
Configure document profiles, research analysis, model-backed feedback and the
Source text-unit retrieval benchmark under Administration → Model assignments.
Give each process that opens encrypted connections the same read-only master
key file through `LENS_MODEL_KEY_FILE`. Research Agent Chat selects an enabled
Chat connection from its catalog. See the
[model assignment contract](../specs/model-connections/api.md#processing-model-assignments).

Before upgrading an existing installation to model assignments, stop new
document preparation submissions and let the old workers finish the queued
runs. Apply the database migrations, configure the purposes that workers
will use, then start the updated workers.

If the configured Research Agent model is unavailable, the turn returns
`model_unavailable` and no capability executes for that turn.
Unexpected SDK or model-adapter exceptions are sanitized to the same stable
`model_unavailable` turn error; the exception text is retained only in
structured server logs and is never returned to the browser.
If the provider returns an empty, reasoning-only, or structurally invalid
streamed response, the runner retries up to five times when no user-visible
text was received. A sixth invalid response returns `model_response_invalid`;
this is distinct from provider connectivity or availability failure.
The `LENS_AGENT_*` variables above are optional. Whole-turn seconds and cumulative
model tokens have no default cutoff; unset or zero leaves them disabled. Existing
deployments that explicitly set 300 seconds or 1,000,000 tokens must remove those
overrides or set them to zero, then restart the backend to adopt the new behavior.
Per-request and finalization seconds also have no default cutoff; unset or zero
disables them. Existing explicit request/finalization limits must likewise be
removed or set to zero when adopting this behavior.
Tool calls and total model cycles retain defaults of 96 calls and 64 cycles;
zero explicitly disables either ceiling. Other settings require finite positive
values (integers for counts).
Retries share `LENS_AGENT_MAX_MODEL_RETRIES` across the turn and approvals,
honor `Retry-After`, and use bounded exponential backoff with jitter.
Invalid values are logged and use their defaults. These limits protect one
technical turn and do not measure scientific completeness. A new Source can
continue beyond six decisions. A batch with only previously seen observations
counts once toward the no-progress limit. Rewording a query that returns the
same successful Source observations is not progress. Different empty queries
and failures retain their requested scope; changed Source content, versions,
and pages remain new observations. This is a repetition guard, not a scientific
completeness judgment. Only explicitly parallel-safe reads share the
parallel-read allowance; writes always require exact approval.

Model/read requests are bounded by `LENS_AGENT_MAX_REQUEST_SECONDS` only when an
operator explicitly enables it. Chat does not inherit
`LLM_REQUEST_TIMEOUT_SECONDS`; Core and feedback clients keep that setting.
If a whole-turn deadline is explicitly enabled, all requests share it.
Finalization respects an explicitly enabled `LENS_AGENT_MAX_FINALIZATION_SECONDS`
and any remaining whole-turn time. Without these limits, the SDK receives an
explicit `timeout=None` and the Runner waits for completion, a connection/stream
failure, or an explicit Stop request. This is not an idle-timeout policy.
Exhausting the whole-turn deadline preserves `resource_budget`, even when no
time remains for a generated summary. A transient provider timeout or connection
failure that returns before that deadline is retried up to five times, sharing
the remaining turn time. If a read uses the remaining time, its completed peers
remain visible with that same resource-limited disposition. An independent
summary-generation failure remains `final_answer_unavailable`. Approved writes retain
their existing completion and exact-approval rules; they are not forcibly
cancelled mid-mutation. Durable checkpoint I/O can also outlive the model/read
deadline.

When enabled, `LENS_AGENT_MAX_MODEL_TOKENS` is an admission threshold for cumulative
provider-reported input plus output usage, not an exact billing ceiling. Usage
is known after a response, so the last admitted prompt can cross the threshold.
An already returned answer is preserved with `resource_budget` and scope
warnings when the threshold is reached, after any required scientific claim
review. Scientific content is withheld if that review cannot finish.
Normal output is capped at the smaller of the remaining reported-token
allowance and `LENS_AGENT_MAX_MODEL_OUTPUT_TOKENS`. One answer-only request may
use its separate `LENS_AGENT_MAX_FINALIZATION_OUTPUT_TOKENS` allowance after
normal tool/token/cycle work stops, provided time remains. For scientific
answers this also covers the claim review and at most one correction followed
by another review; all usage is recorded and the original turn deadline still
applies. Finalization cannot resume tools or execute an unchecked draft. These generated-token
limits include reasoning tokens. A provider `length` finish reason is a
truncated response, not a completed answer or executable tool request.

`LENS_AGENT_CONTEXT_TOKENS` is the total request window, default 200,000.
Configure it for the deployed model; it is not inferred from cumulative usage.
System instructions, tools, complete message envelopes, review payloads and
reserved output all count. Estimates use cl100k with 20% reserve and a protocol
margin because compatible providers may use different tokenizers. Oversized
requests fail locally before provider submission. Completed operations are
compacted into provisional research notes; original messages remain stored.
Notes retain conditions, unresolved checks and exact basis message references,
but scientific review requires actual records and Sources, not the summary.
Compaction failure cannot erase the original research history.

Agent context estimation uses the `cl100k_base` vocabulary bundled with the
installed LiteLLM distribution. An explicit `TIKTOKEN_CACHE_DIR` or
`DATA_GYM_CACHE_DIR` takes precedence and must contain the verified vocabulary.
A missing or damaged local file fails the Task with `tokenizer_unavailable`
before model submission. Check the installed environment from `backend/` with
`python -c 'from agent_core.context.builder import local_context_encoding; print(local_context_encoding().name)'`.
The expected output is `cl100k_base` with no download.

Chat uses cancellable async model I/O and closes response streams on success,
error, and cancellation. There is no detached synchronous provider thread.
Closing local I/O does not guarantee immediate remote cancellation or zero
billing for an in-flight request. Chat disables hidden SDK retries;
`LLM_MAX_RETRIES` remains applicable to other model clients. The Runner owns
its bounded response retries and records usage from invalid responses when
available. Missing usage is counted explicitly; time, per-request output,
tools, and the emergency cycle ceiling still bound execution.

Successful finalization returns `completed` with a completion reason and scope
warnings; provider or finalization failures remain technical failures.
Structured cycle logs contain IDs, counts, usage, and termination reasons,
never full arguments, paper bodies, credentials, or hidden reasoning.

Streaming Chat sends an initial waiting event and a heartbeat every 15 seconds.
Heartbeats advance elapsed time while retaining the latest cycle and completed
tool counts. They indicate a live wait, not a new scientific observation.
The message stream starts a background turn; closing that stream does not
cancel the job. Response snapshots and trajectory reads recover the same job,
including after page reload. The frontend abandons an event stream after 30
seconds without data and reconnects through the existing snapshot/events path.
This is an idle transport limit, not a total research deadline. Development
Vite proxying and browser fetch impose no configured whole-turn deadline here.
External proxies must permit streaming and allow the 15-second heartbeat.
Acceptance harnesses must record their own wait limit and distinguish a harness
deadline from an HTTP failure. A 360-second harness wait cannot establish that
a long research task completes with the new defaults. Choose a wait appropriate
to the acceptance scenario; if an operator explicitly configures a finite turn
budget, allow at least 60 additional seconds for persistence and UI settling.

## Initialize Or Upgrade The Schema

For a populated `20261118_0103` database, use the staged
[Conversation and Research cutover](chat-retirement.md) for both databases,
resources, archive validation and rollback. It includes separate checks before
`b71000000007` and `20261211_0122`.

Alembic is the only schema authority. Application startup never creates or
changes tables. Existing model registries with environment references require
the [credential import](model-key-operations.md#first-cutover-of-an-existing-database)
before the final migration. For a fresh database, run:

```bash
alembic upgrade head
alembic current --check-heads
```

Historical SQLite or JSON data requires a separate import.

Revision `20260924_0065` removes the retired Chat correction workflow: exact
model-call records, cases, samples, reviews, datasets, and candidates. Back up
those six tables before upgrading if their historical contents are needed.
Ordinary Chat sessions, messages, usefulness feedback, and research artifacts
are retained. Downgrading recreates the retired schema but cannot recover its
deleted rows; data recovery requires the backup. Revisions `0060`-`0064` remain
in migration history so existing databases can upgrade normally.

Check the schema revision of an existing replay database before starting a
real-model run. A missing `document_preparations` table with code at revision
`20260908_0055` indicates an incomplete upgrade, not unavailable scientific
evidence. Upgrade a disposable copy of the old database and compare Source,
Profile, Paper Map, Evidence, and Finding records before using it for replay.
Do not manually add columns or stamp the revision to bypass a failed migration.

A missing retired Conversation column during a cutover means the database is
using an old schema. Run the Chat retirement procedure against a disposable
copy, then verify an authenticated `POST /api/v1/conversations`. Successful
login or document reads alone do not exercise the Conversation write schema.

The `0050`-`0055` aggregate migrations preserve existing PostgreSQL references
using native table alterations. Pre-merge Evidence and Finding child tables
are authoritative over stale analysis-summary copies. For a database already
upgraded with an older defective migration, editing that migration will not
rerun it: compare with a pre-upgrade backup before any recovery. Dropped child
records cannot safely be reconstructed from an empty summary.

## Start the Backend

```bash
uvicorn main:app --reload --port 8010
```

Primary local endpoints:

- API docs: `http://localhost:8010/api/docs`
- OpenAPI: `http://localhost:8010/api/openapi.json`

## Common Verification Commands

```bash
pytest -q
python3 ../scripts/check_docs_governance.py
```

Run the PostgreSQL migration tests only against a disposable database whose
name ends in `_test`. The [test fixtures](../../tests/README.md#shared-postgresql-test-database)
apply Alembic in private schemas and remove them at teardown. The user-service
tests can share this database. Do not run manual migrations in its `public` schema.

```bash
export LENS_TEST_DATABASE_URL='postgresql+psycopg://lens:<password>@localhost:5432/lens_test'
pytest -q tests/integration/persistence/test_migrations.py tests/integration/persistence/test_legacy_aggregate_migrations.py
```

For the supported Compose deployment, health diagnosis, upgrade, backup, and
restore procedures, use [`../../../deploy/README.md`](../../../deploy/README.md).
That document is the deployment operations authority; this runbook does not
duplicate its destructive restore commands.

## Operational Notes

The former Feedback workbench consumers and sample workers are retired. Current
Conversation answer ratings are saved synchronously with no analysis queue or
background Feedback process. Historical Feedback tables remain available to the
migration and archive procedures until their storage retirement checkpoint.

- Application log timestamps use China Standard Time and include the explicit
  `+0800` offset. Persisted domain and runtime timestamps remain UTC.
- Structured product state persists in PostgreSQL. `backend/data` holds
  immutable object bytes and disposable runtime scratch.
- Document preparation creates Source parser settings from the owning
  Document's stored bytes and environment variables; no `default.yaml` file is
  required in Docker volumes.
- Public HTTP paths are split between `/api/*` for docs and static assets and
  `/api/v1/*` for business APIs.
- Clients read readiness per Document. Ready papers may be selected for
  Objective discovery or analysis while other papers remain stored, processing,
  or failed.
- Document preparation starts as a process-local asyncio background task. The
  request returns after scheduling, and clients poll the Document Preparation
  GET endpoint for persisted progress. There is no dedicated preparation worker,
  execution queue, or external task broker.
- Objective analysis starts as a process-local asyncio background task. An
  application semaphore allows four analyses to execute concurrently per
  backend process. Additional in-process tasks wait on that semaphore; this is
  concurrency admission, not a durable queue. Synchronous model and scientific
  computations run outside the event-loop thread, while all PostgreSQL access
  uses awaited task-local `AsyncSession` transactions. There is no dedicated
  Objective executor queue or external task broker; persisted Objective
  analysis rows remain the status authority used by the polling API.
- Startup marks orphaned queued or running Document preparation runs failed with
  the `interrupted` node and returns affected `processing` Documents to `stored`.
  Research-facing status reports this as `not_started`. The next preparation
  request is a new attempt and may reuse fingerprint-matching Source and Profile
  artifacts.
- Startup marks orphaned queued or running Objective analyses failed with
  `analysis_interrupted`. Unpublished interrupted work is exposed as
  `not_started`; any previously published analysis remains readable until a new
  analysis succeeds and is published atomically.


## Shared Model Connection Registry

Migration `20261025_0089` adds one PostgreSQL `model_connections` table. Operators
maintain it with their approved database tools; the application exposes no
configuration CLI, administrator API, or configuration write route. Migration
`20261101_0091` removes configuration revisions: `connection_id` is the primary
key, and each row is one complete address, model and credential configuration.
Multiple models at the same address use distinct connection IDs. Enabling a row
does not verify the provider.

Store provider keys as authenticated ciphertext in `api_key_ciphertext`.
A NULL value is reserved for services that require no API key. Keep plaintext
keys out of SQL history, database exports, browser state and model audit payloads.

The following example configures two models at a local endpoint without
provider authentication in a disposable database:

```sql
INSERT INTO model_connections (
  connection_id, display_name, base_url, model,
  enabled, context_window_tokens, max_output_tokens,
  request_timeout_seconds, created_at, updated_at
)
VALUES
  ('lab-a', 'Lab A', 'http://localhost:11434/v1', 'lab-chat-a',
   true, 65536, 8192, 180, now(), now()),
  ('lab-b', 'Lab B', 'http://localhost:11434/v1', 'lab-chat-b',
   true, 65536, 8192, 180, now(), now());
```

`list_enabled()` and `read_enabled(connection_id)` expose enabled configurations;
`read(connection_id)` also reads disabled rows. To hide a configuration from
selection, set `enabled = false` and update `updated_at`. Each row stores the
current configuration.

Before upgrading an existing registry, check for repeated IDs:

```sql
SELECT connection_id, COUNT(*)
FROM model_connections
GROUP BY connection_id
HAVING COUNT(*) > 1;
```

Migration `20261101_0091` stops before changing the table if IDs repeat. Assign
distinct IDs to the configurations to retain, then rerun the migration; it never
chooses or deletes a row automatically. Other configuration values are preserved.
Downgrading this migration restores the old schema with revision 1 for every
row; discarded revision numbers cannot be recovered. Migration `20261025_0089`
still refuses to drop a nonempty registry.

Treat `connection_id` as a stable configuration identity. If an address or
model must change, insert a new row with a new ID. Disabling the old row can
happen immediately; keep its address/model intact while a response depends on
it. The application does not maintain configuration history.


### Chat Binding and Operational Recovery

Before enabling registry-backed Chat, add the intended enabled connections.
Available rows sort by `priority` descending, then `display_name` and
`connection_id` ascending. The first row is the default for a browser with no
saved choice for this account and for API clients that omit a choice. `priority` defaults to `0`;
set the preferred model higher, for example:

```sql
UPDATE model_connections SET priority = 100, updated_at = now()
WHERE connection_id = 'gpt-6-luna';
```

Migration `20261102_0098` adds this field to existing rows with value `0`.
Remove the obsolete `LENS_DEFAULT_MODEL_CONNECTION_ID` from `backend.env`;
Chat no longer reads it. An omitted choice with no enabled row fails with
`model_connection_default_unavailable`; there is no fallback to `LLM_MODEL`.
Priority edits take effect on subsequent directory reads and new API requests
without a restart. The browser remembers each account's explicit choice on this
device. If that connection disappears from the catalog, the composer asks the
researcher to choose another model. Sending, editing and regenerating all use
the model shown in the composer.
Running answers and pending approvals retain the selected `connection_id` in their
response snapshot; model-call audits record the same binding. Disabling a row
only blocks new questions. It does not cancel generation or revoke credentials.
An event-stream reconnect only reads saved state and never selects a model.

Drain or explicitly interrupt unfinished pre-registry answers before rollout.
Completed history without a binding remains readable. An old unbound approval
must not be assigned a fabricated connection; it fails with
`model_connection_binding_missing`. Keep a referenced row readable while a
response or approval still depends on it. A missing row fails explicitly rather
than substituting another enabled choice. If credential decryption fails, restore
the matching database and master key. Construction fails before an approved write is
claimed, so the approved action remains unexecuted. If either a saved approval
or rejection has no result, the trajectory exposes it as `retryable_decision`.
After restoring the original configuration, resubmit the saved decision and
`arguments_digest` to the existing tool-call decision endpoint. The browser retry
control is a later frontend step. Reloading, reconnecting or choosing a model
for the next question never starts this action. Retry preserves the exact
decision, call digest and bound connection ID; a rejected action is never
executed. Once a result exists, `retryable_decision` becomes null and repeated
submissions cannot run it again.

JSON selection failures use HTTP 200 with the existing business error envelope:
`200204` for an unavailable selection, `200205` for configuration/key failures,
and a stable reason under `data.code`. After an SSE response has started, the same
failure is an `error` event. Check the envelope/event, not HTTP status alone. `model_unavailable` after dispatch denotes
a provider/runtime failure and keeps existing research results; it is not a
claim that the literature has no evidence. Credentials and provider response
bodies must remain outside browser errors and audit request JSON.


### Per-Connection Request Limits

The three nullable limit fields use NULL to mean no connection-specific value,
not unlimited. Agent defaults come from `LENS_AGENT_CONTEXT_TOKENS` (200000),
`LENS_AGENT_MAX_MODEL_OUTPUT_TOKENS` (16384),
`LENS_AGENT_MAX_FINALIZATION_OUTPUT_TOKENS` (8192), and
`LENS_AGENT_MAX_REQUEST_SECONDS` (no elapsed deadline); parentheses give built-in values
when the environment variable is absent. Context and both output limits take
the smaller of the global Agent value and the selected row's non-NULL value.
Raise the global cap as well when enabling a larger context window.

The effective SDK timeout is the smaller of the explicit Agent cap and the
selected row's non-NULL `request_timeout_seconds`; either can supply a limit
alone. When neither is set, Chat disables the SDK timeout explicitly. For
example, with an Agent cap of 90 seconds, a NULL row timeout yields 90 seconds,
a row value of 20 yields 20, and a row value of 180 yields 90. The shared
`LLM_REQUEST_TIMEOUT_SECONDS` does not affect Chat. The per-response Runner
does not change shared global limits.

Provider usage records consumption for each request, not context capacity.
Budget the current complete input plus reserved output and safety headroom;
do not subtract cumulative usage over previous calls from the window. Operators
obtain capacity from the actual model/provider specification. Missing defaults,
missing bound rows, and unreadable credentials still fail explicitly;
limit fallback never substitutes another provider or credential.
