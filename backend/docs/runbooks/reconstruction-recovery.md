# Recover the missing inputs of a rejected v1 screening attempt

Use this procedure when a researcher has already reconstructed the papers
and the first analysis stopped at screening with
`research_selection_reference_invalid`. A fresh review of a published
historical snapshot follows the [legacy Objective procedure](chat-retirement.md#5-continue-one-historical-objective).

## Establish what was read

Work on a private, offline restore with the current schema. Retain a separate
restore-tested dump from before the repair. Keep the original database and
paper files unchanged. Stop writers to the restore throughout inspection and
repair. The tool locks existing rows during application. It cannot prevent a
separate importer from inserting a new reference to an experiment.

From `backend/`, point `LENS_DATABASE_URL` at the restore. Use the exact
Workspace and Work Item IDs and the **latest completed screening Task** from
Objective progress. Use the same connection settings for `psql`. Confirm the
database name, schema, server and Alembic revision before continuing.

```bash
set -euo pipefail
umask 077
set -C
mkdir -m 700 "$REPORTS"
psql -XAt -v ON_ERROR_STOP=1 -c 'SELECT current_database(),current_schema(),version_num FROM alembic_version'
alembic current --check-heads
scope=(--workspace-id "$WORKSPACE_ID" --work-item-id "$WORK_ITEM_ID" --screening-task-id "$SCREENING_TASK_ID")
python scripts/recover_reconstruction.py "${scope[@]}" > "$REPORTS/inspect.json"
```

Inspection runs in a read-only, repeatable-read transaction. A blocked report
exits with status 2. Inspect the report even if the shell stops. Keep it private
because it contains research identifiers. Write a new report on each run.

- Confirm the active child is at revision 1, `selecting_experiments`, with one
  unpublished `running / selection_ready` v1 analysis. Check the parent intake,
  Workspace context, question, original document order and analysis inputs.
- Match the reconstruction and each completed screening attempt with the
  persisted Operations and frozen experiments. This repair supports one
  successful draft and one unshared, unselected experiment per document.
  A historical read must precede its draft and match the parsed version,
  canonical digest, label, preparation fingerprint and document identity.
- Compare each `draft_objective_id` with the target. The authoring tool can
  name another candidate from the same intake. `different_draft_objective`
  flags this for human review. Inspect the paper and both questions. Accept
  only the paper-local provenance. The researcher decides its relevance in
  the new screening attempt. An unknown candidate blocks repair.
- Verify each paper's `read_labels`, `experiment_refs`, source version and
  digests against the original draft and its reads. Record the reviewer,
  evidence, backup identity and decision with the report. A partial repair,
  changed input, conflicting existing reference, unresolved operation or
  insufficient proof requires manual investigation. Keep the historical
  diagnostic. Reading the current PDF cannot establish a past read.

## Apply the reviewed change on the restore

Set `REVIEW_DIGEST` to the reviewed report's `review_digest`. The command
rechecks the evidence under locks. It adds the missing document IDs and
Objective snapshot to the reconstruction checkpoint and the missing
experiment-level `source_refs_json` lists. The original drafts, screening
checkpoints, measurements, bindings, version numbers and publication pointers
stay intact. The command runs the normal input validation before commit.

```bash
python scripts/recover_reconstruction.py "${scope[@]}" --apply-digest "$REVIEW_DIGEST" > "$REPORTS/applied.json"
python scripts/recover_reconstruction.py "${scope[@]}" > "$REPORTS/after.json"
python - "$REPORTS" <<'PY'
import json, sys
from pathlib import Path
before, applied, after = [json.loads((Path(sys.argv[1]) / f'{name}.json').read_text())
                          for name in ('inspect', 'applied', 'after')]
assert applied['applied'] and not after['missing_scope'] and after['missing_references'] == 0
assert before['review_digest'] == applied['review_digest'] == after['review_digest']
PY
```

An identical application before resuming writes nothing further. A different
digest or failed validation rolls back the transaction. If a committed change
needs reversal, discard the offline candidate and restore the pre-repair dump
into an empty database. Preserve all reports and investigate before proceeding.
Any switch of the active installation requires the [cutover and rollback procedure](chat-retirement.md#6-cutover-and-rollback).

## Resume the research decision

The repair creates no Task and invokes no model. Revalidate a saved proposal
only when it can account for every input. A proposal missing one paper remains
rejected with `research_coverage_invalid`. To obtain a new review, explicitly
retry the named attempt using the [stage contract](../specs/research-work-item/task-execution.md).
Verify that the experiment versions are unchanged. When a new analysis is
needed, the old one closes with `research_analysis_superseded` in the same
transaction. Synthesis requires a separate action. For a simulation reported
only in an abstract, verify the limited observations against that passage and
check the fixed-version JSON and CSV. An incomplete review alone cannot
establish an evidence gap or publish a Finding.
