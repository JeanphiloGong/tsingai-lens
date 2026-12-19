# Preserve a populated Lens installation through the module cutover

This procedure covers PostgreSQL `20261118_0103` and Goose 5 through
`20261219_0130` and Goose 6. Rehearse it on isolated restores before scheduling
maintenance. The examples use Bash from `backend/` with PostgreSQL 18 tools,
Goose and the project's Python environment. The two archive acknowledgements
are operator decisions. An ordinary upgrade cannot supply the evidence for them.

## 1. Establish the recovery point

For the final capture, stop writes from Web, user-service, every worker and
scheduled job. Keep PostgreSQL available. Record the old image digests, role
owners, grants, volumes, effective configuration, database versions, clock and
storage roots. Check for pending approvals, running work and unknown external
results. Preserve their identifiers and resolve uncertain writes with the
operator before reopening access. Never replay a tool as part of migration.

Take custom-format dumps of **both** databases from the same maintenance
window. Keep role definitions and grants under separate access controls.
Independently back up the deployment bundle, environment files, identity CA,
client/server certificates and private keys, public TLS, and the full `data/`
tree, including extra collections, derived objects, historical exports, logs,
empty directories and any old `lens.sqlite` file. Inventory existing `backups/`
separately so the capture cannot recursively include its own output. Preserve
previous recovery points under their original access controls.
Back up `model-secrets/model-key` separately under the installation's secret
controls. Follow [model credential recovery](model-key-operations.md). A running
installation's separate dumps only establish rehearsal inputs. A dump at `0099`
requires the earlier credential import and cannot substitute for `0103`.

Use a new private directory, `umask 077`, encrypted backup storage and an
off-host copy. Capture each dump on the PostgreSQL side or redirect a checked
non-TTY binary stream to a new file. Keep stderr separate. With Podman, use
`podman exec -i` for input redirection. Check each producer's exit status,
size and SHA-256 at both ends. A readable `pg_restore --list` covers the
catalog only. Restore the entire dump with error checking. Do not reuse a
populated target or overwrite an earlier backup or report.

### Check the complete file restore

Use Python 3.11 or later on Linux. Set `DEPLOY` to the original deployment,
`CAPTURE` to a new private directory outside it and `RESTORED` to an empty
restore directory on the isolated server. Create the file inventory during the
same write freeze as both dumps. Keep paths and manifests private. For example,
with `CAPTURE` on encrypted storage, run the following from `backend/`.

```bash
set -euo pipefail
umask 077
set -C
mkdir -m 700 "$CAPTURE"
python scripts/verify_installation_files.py "$DEPLOY/data" --report "$CAPTURE/data.json"
python scripts/verify_installation_files.py "$DEPLOY/backups" --report "$CAPTURE/old-backups.json"
tar --acls --xattrs --numeric-owner -C "$DEPLOY" -cf - data > "$CAPTURE/data.tar"
(cd "$CAPTURE" && sha256sum data.json data.tar old-backups.json > files.sha256)
```

Copy the archive and inventories to independently protected storage, verify
checksums against a trusted copy and restore with the appropriate account.
Keep the runtime bundle, role definitions, certificates and separately
controlled master-key backup with their own checksums and access records.
Run the following on the restore server with `CAPTURE` pointing at the copy.

```bash
set -euo pipefail
umask 077
(cd "$CAPTURE" && sha256sum -c files.sha256)
mkdir -m 700 "$RESTORED"
tar --acls --xattrs --same-permissions -C "$RESTORED" -xf "$CAPTURE/data.tar"
python scripts/verify_installation_files.py "$RESTORED/data" \
  --compare "$CAPTURE/data.json" --report "$RESTORED/data-diff.json"
export RESTORED_DATA="$RESTORED/data/backend"
```

Require zero missing, extra and changed paths. The comparison covers directory
and file modes, file sizes and content digests. Check owners, ACLs, extended
attributes and container mount access separately. Review hard links, symbolic
links and special files separately if the utility stops. Any drift requires a
new stable capture. A valid SQLite integrity check on a copy confirms file
readability. Identify the active database from the running configuration.

## 2. Restore and inventory both databases

Use a private PostgreSQL server with peer authentication or an equivalently
restricted connection. Keep the restored application offline. Disable external
mail, model calls, workers and outbound writes. The examples use `PGHOST`,
`PGPORT` and `PGUSER` for this server. Set `BACKUP` to the verified backup,
`REPORTS` to a new private directory, and `RESTORED_DATA` to an independent
restore of `data/backend`. Keep these directories outside the checkout.
Record each source database's owner, encoding, locale provider, collation,
character classification and collation version. Set `APP_LOCALE` and
`USER_LOCALE` to the recorded values for a libc deployment where `datcollate`
and `datctype` agree. For other configurations reproduce the source provider
and individual settings. Restore the owning roles before the databases.

```bash
set -euo pipefail
umask 077
mkdir -m 700 "$REPORTS"
createdb -T template0 --locale="$APP_LOCALE" --encoding=UTF8 -O lens baseline
createdb -T template0 --locale="$USER_LOCALE" --encoding=UTF8 -O lens_users identity
pg_restore --single-transaction --exit-on-error -d baseline "$BACKUP/lens.dump"
pg_restore --single-transaction --exit-on-error -d identity "$BACKUP/lens_users.dump"
createdb -T baseline -O lens candidate
createdb -T identity -O lens_users users_candidate
psql -XAt -d candidate -c 'SELECT current_database(),version_num FROM alembic_version'
psql -XAt -d users_candidate -c 'SELECT version_id FROM goose_db_version ORDER BY id DESC LIMIT 1'
```

For an isolated single-role content check only, `--no-owner --no-privileges`
may be used on the restores. Separately verify the real owner and ACL restore
before cutover. Keep both source databases unchanged. Point `LENS_DATABASE_URL`
at `candidate` and `USER_DATABASE_URL` at `users_candidate` on the same isolated
server. For a local peer-authenticated socket the following avoids embedded
passwords. Check that Alembic and Goose report the expected initial versions.

```bash
export LENS_DATABASE_URL="postgresql+psycopg://$PGUSER@/candidate?host=$PGHOST&port=$PGPORT"
export USER_DATABASE_URL="host=$PGHOST port=$PGPORT user=$PGUSER dbname=users_candidate sslmode=disable"
alembic current
goose -dir ../user-service/migrations postgres "$USER_DATABASE_URL" up
python scripts/verify_migration.py users identity users_candidate --report "$REPORTS/users.json"
alembic upgrade b71000000006
python scripts/verify_migration.py intermediate baseline candidate --report "$REPORTS/before-retirement.json"
pg_dump -Fc -f "$REPORTS/intermediate.dump" candidate
sha256sum "$REPORTS/intermediate.dump" > "$REPORTS/intermediate.sha256"
createdb -T template0 --locale="$APP_LOCALE" --encoding=UTF8 -O lens intermediate
pg_restore --single-transaction --exit-on-error -d intermediate "$REPORTS/intermediate.dump"
python scripts/verify_migration.py restore candidate intermediate --report "$REPORTS/archive-restore.json"
```

The verifier reads the original physical columns in repeatable-read, read-only
transactions. It compares a sorted multiset of full-row SHA-256 digests,
including nulls, JSON, IDs and UTC timestamps. Review user/group memberships,
new publisher permissions, audit and session counts. Confirm every Workspace
and Conversation owner exists in the user database. Preserve non-user system
actors as recorded. Also compare sequence states, roles, ACLs and extensions
separately. The row reports cover the public application tables.

## 3. Backfill Conversation paths and verified Task links

At `b71000000006` the original linear positions, tool calls and response
snapshots coexist with the new columns. Run against `candidate` only. Select the
linear histories from the restored installation, including empty Conversations.
For an installation with existing branches, review those separately. The
following selection covers a fresh transition from `0103`.

```bash
psql -XAt -v ON_ERROR_STOP=1 -d candidate -c \
  'SELECT conversation_id FROM chat_conversations ORDER BY conversation_id' > "$REPORTS/linear.ids"
mapfile -t conversations < "$REPORTS/linear.ids"
if ((${#conversations[@]})); then
  python scripts/backfill_conversations.py "${conversations[@]}" > "$REPORTS/paths.json"
fi
python scripts/backfill_agent_tasks.py > "$REPORTS/agents.json"
```

Keep the **first** successful Agent report. A second pass must create zero
Tasks, Operations and ModelCall links. Compare the selected tip and every
parent edge, Fork owner and source, answer content, Source contexts, original
rating author and response digest. Investigate every unresolved path before
retirement. Review `unresolved_response_ids`, `unlinked_tool_call_ids`,
`unlinked_model_call_ids`, `unresolved` and `reconciliation_operation_ids`.
Run the read-only write review on the independently restored **intermediate**
archive before retiring Chat storage. It reads the original tool and decision
columns, including writes without a verified producing Task.

```bash
python scripts/review_legacy_writes.py intermediate --report "$REPORTS/write-review.json"
```

Exit status 2 with a report means that `requires_review` lists calls needing
an operator decision. Stop here and investigate them. A missing report or a
command error requires investigation too. The report retains each original
call ID and marks a Fork copy with `copied_from_call_id` only when every
parent agrees on ownership, the branch point, the assistant message and the
full call record apart from its local IDs. Counts include copies. The number
of distinct queued versions uses the Workspace, Objective and analysis version.
A queued call can point to a failed analysis. A copied approval confers no
authority to execute a tool. Keep the report private and record the operator's
decision and supporting evidence for each unresolved call alongside it.

Check unlinked calls against `chat_tool_calls` for pending approvals, unknown
outcomes and external side effects. Match queued analysis requests to the
original Workspace, Objective ID and version. Record the resulting status,
including any failure. For each pending approval record the tool call ID,
argument digest, decision, execution timestamps and result state. Where no
decision or execution occurred, keep the proposal unexecuted and have its
owner decide whether to submit a fresh action after cutover. Keep the full
intermediate dump and the review decisions with the reports. ModelCall and
tool histories without a verified final answer stay unassigned. A matching historical rating remains
readable by its author. A missing Task never grants rating write permission.

The intermediate archive retains the full tool calls, snapshots, old permission
settings, Fork metadata, analysis jobs, Feedback datasets, exports, annotations,
legacy checkpoints and PipelineRun history. It must remain independently
restorable for audit. The current application exposes only supported records.

## 4. Verify the Research and document transition

After reviewing the archive and backfill, advance through `0121`. Compare the
PipelineRun table before acknowledging its removal. Active executions and
inconsistent preparation identities require operator review. `0117` stores
original Objective rows before changes. `0121` copies the historical preparation
status and uses the earlier profile fingerprint with source fallback. A legacy
classifier lacks the new navigation description. The original JSON stays in
storage and a new profile needs an explicit refresh. Keep earlier Sources and
publication pointers fixed during the rehearsal.

```bash
alembic -x chat_history_archived=true upgrade 20261211_0121
python scripts/verify_migration.py pipeline intermediate candidate --report "$REPORTS/pipeline.json"
```

Restore the entire `collections/` tree into an empty `workspaces/` directory
under the new data root. Preserve storage keys exactly, including filenames
containing spaces. Keep the old tree intact. Compare all relative paths and
file contents, including unreferenced objects. Inspect a non-empty destination
before proceeding. For a clean restore use the following commands.

```bash
mkdir -m 700 "$RESTORED_DATA/workspaces"
rsync -a "$RESTORED_DATA/collections/" "$RESTORED_DATA/workspaces/"
rsync -anc --delete --itemize-changes "$RESTORED_DATA/collections/" "$RESTORED_DATA/workspaces/" > "$REPORTS/resource-diff.txt"
test ! -s "$REPORTS/resource-diff.txt"
alembic -x pipeline_history_archived=true upgrade 20261219_0130
alembic current --check-heads
alembic check
python scripts/verify_migration.py cutover intermediate candidate \
  --backfill "$REPORTS/agents.json" --workspaces "$RESTORED_DATA/workspaces" \
  --report "$REPORTS/cutover.json"
```

Require zero errors. The checks cover retained columns, archived Objective
identities and payloads, current publication pointers, paths, original file
sizes and hashes, preparation identities, required policy restrictions and
Agent links. A changed plan or derivation may require a separate documented
source mapping. Never waive a mismatch solely because counts agree. Retain
read-only Workspace policy if a legacy Workspace or Conversation required it.
Other inherited policies start at `confirm` for future writes. Have owners
review these settings before enabling automation. Do not treat a migrated Task
policy default as proof of historical authorization.

Run authenticated API and browser checks for ownership, denied access, paths,
ratings, source reads, historical and current Findings, and fixed-version
JSON/CSV. Verify both restored services with their matched mTLS certificates,
TLS endpoint, login/session validation, model assignments and master key.
Test an owner and an unrelated account. Verify logout revokes the original
cookie over HTTP and gRPC. Validate the public HTTPS chain and hostname, then
check the origin with its own configured trust anchor. A rehearsal using test
accounts or temporary certificates must record those substitutions.
Restore-test a post-migration dump independently. Record any remaining gaps.

## 5. Continue one historical Objective

Select by exact Workspace and Objective identity. The command inspects the
latest numeric version and its matching archive, confirmed scope, publication,
current preparations and Work Items. A blocked report exits with status 2.
Review changed inputs with the researcher before accepting a fresh reading.

```bash
python scripts/migrate_legacy_research.py --workspace-id "$WORKSPACE_ID" \
  --objective-id "$OBJECTIVE_ID" --report "$REPORTS/inspect.json"
```

For a reviewed, eligible scope repeat with `--apply` and a fresh report path.
Use `--reread-changed-sources` only after reviewing fingerprint drift. Repeating
an identical request reuses the deterministic Work Item. A different existing
scope, corrupt archive, unstable or failed analysis, missing document or
unavailable publication blocks automatic continuation. Record a human decision
for these cases. The new Work Item starts at `defining_scope`, revision zero.
The first user action reads Sources and reconstructs experiments. No Task,
Selection, scientific Finding or publication is created by the script.

## 6. Cutover and rollback

Obtain maintenance approval and repeat the verified procedure from a fresh
write-frozen capture. Keep old images, resources and both old databases
available until acceptance. Switch both services together, verify the same
checks through the deployed endpoints, and resume workers and writes only
when the operator accepts the result. On any failure, keep maintenance mode,
retain the failed candidate and reports, and return both services to the
matched old databases, volumes, configuration, certificates, master key and
image digests. Verify the old versions, login, original documents, Chat and
published analyses before reopening. If new writes have occurred, capture
and reconcile them before any rollback. Several revisions are irreversible.
Revision `0130` also reconciles the original JSON columns and Finding indexes
with the bundled fresh-install schema. For a database already beyond an older
destructive `0117`, it creates only the missing archive table. Use a
pre-retirement backup to recover lost facts and verify the original permission
settings and preparation states. Never stamp past a failed revision.
