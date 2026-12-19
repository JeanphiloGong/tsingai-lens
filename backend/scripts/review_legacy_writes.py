"""Inspect original write decisions on a restored b71000000006 Chat archive.

Use PG* settings for an offline PostgreSQL server. The private report has one
entry per call, even when a Fork records the same Objective and version.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys

from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_core.domain.models import digest_arguments  # noqa: E402
from scripts.verify_migration import connect  # noqa: E402


def classify(row):
    if (
        row["risk"] != "write"
        or not row["owner_matches"]
        or not row["assistant_matches"]
        or not isinstance(row["arguments"], dict)
        or digest_arguments(row["arguments"]) != row["arguments_digest"]
    ):
        return "needs_reconciliation"
    undecided = not any(row[key] is not None for key in (
        "decided_at", "decision_user_id", "decision_arguments_digest", "started_at",
    ))
    if (undecided and row["status"] == "approval_required" and row["finished_at"] is None
            and not row["has_result"] and not row["error_code"]):
        return "pending_approval"
    if (undecided and row["status"] == row["result_status"] == "failed"
            and row["error_code"] == row["result_error_code"] == "invalid_tool_batch"
            and row["finished_at"] and row["result_data"] == {}):
        return "failed_before_execution"
    if (
        row["status"] != "succeeded" or row["decision_basis"] != "explicit"
        or row["decision_user_id"] != row["user_id"]
        or row["decision_arguments_digest"] != row["arguments_digest"]
        or not (row["decided_at"] and row["started_at"] and row["finished_at"])
        or not row["decided_at"] <= row["started_at"] <= row["finished_at"]
        or row["error_code"] or row["result_error_code"] or not row["objective_matches"]
        or not isinstance(row["result_data"], dict)
    ):
        return "needs_reconciliation"
    args, result = row["arguments"], row["result_data"]
    if row["objective_id"] != result.get("objective_id"):
        return "needs_reconciliation"
    if row["name"] == "create_objective_candidate":
        if (row["result_status"] == "succeeded" and result.get("confirmation_status") == "candidate"
                and row["question"] and row["question"] == args.get("question")):
            if row["created_by_tool_call_id"] == row["tool_call_id"]:
                return "candidate_creator_matches"
            return "candidate_creator_differs"
        return "needs_reconciliation"
    if args.get("objective_id") != row["objective_id"] or row["confirmation"] != "confirmed":
        return "needs_reconciliation"
    if (row["name"] == "confirm_objective" and row["result_status"] == "succeeded"
            and result.get("confirmation_status") == "confirmed"):
        return "confirmation_recorded"
    analysis = result.get("analysis")
    if (row["name"] == "start_objective_analysis" and row["result_status"] == "queued"
            and isinstance(analysis, dict) and analysis.get("status") == "queued"
            and type(analysis.get("analysis_version")) is int
            and analysis["analysis_version"] == row["analysis_version"]
            and row["analysis_matches"] and row["analysis_status"] in {"failed", "succeeded"}
            and row["analysis_status"] == row["payload_status"]):
        return "queued_analysis_" + row["analysis_status"]
    return "needs_reconciliation"


def original_call(row, by_id):
    # Compare each inherited call with its immediate parent before following
    # a second Fork. A missing parent or cycle cannot establish execution.
    seen = set()
    while row["fork"]:
        identity = row["tool_call_id"]
        if identity in seen or row["fork_position"] is None or row["message_position"] is None:
            return None
        if row["message_position"] > row["fork_position"]:
            break
        if not row["parent_matches"] or row["parent_call_id"] not in by_id:
            return None
        seen.add(identity)
        row = by_id[row["parent_call_id"]]
    return row


def review(db):
    if db.execute("SELECT version_num FROM alembic_version").fetchall() != [("b71000000006",)]:
        raise ValueError("Expected a restored b71000000006 archive")
    # These columns belong to the retired Chat ledger. LEFT JOIN keeps calls
    # with broken references visible for manual reconciliation.
    query = """
        SELECT t.tool_call_id, t.session_id, t.name, t.risk, t.status, t.arguments,
               t.arguments_digest, t.decision_basis, t.decision_arguments_digest,
               t.decision_user_id, t.decided_at, t.started_at, t.finished_at,
               t.error_code, t.result_status, t.result_error_code, t.result_data,
               (t.result_status IS NOT NULL OR t.result_data IS NOT NULL OR
                t.result_resource_refs IS NOT NULL OR t.result_warnings IS NOT NULL OR
                t.result_error_code IS NOT NULL OR t.result_error_message IS NOT NULL) AS has_result,
               c.user_id, c.workspace_id, c.parent_session_id IS NOT NULL AS fork,
               c.user_id = w.owner_user_id AS owner_matches,
               m.role = 'assistant' AS assistant_matches,
               m.position AS message_position, c.fork_position, pt.tool_call_id AS parent_call_id,
               (m.position < c.fork_position AND anchor.position = c.fork_position
                AND p.user_id = c.user_id AND p.workspace_id = c.workspace_id
                AND c.root_session_id = coalesce(p.root_session_id, p.conversation_id)
                AND c.created_at >= p.created_at AND m.role = pm.role
                AND m.content = pm.content AND m.created_at = pm.created_at
                AND m.source_contexts::jsonb = pm.source_contexts::jsonb
                AND (to_jsonb(t) - 'tool_call_id' - 'session_id' - 'assistant_message_id') =
                    (to_jsonb(pt) - 'tool_call_id' - 'session_id' - 'assistant_message_id')) AS parent_matches,
               o.objective_id, o.created_by_tool_call_id, o.payload->>'question' AS question,
               o.payload->>'confirmation_status' AS confirmation,
               (o.payload->>'collection_id' = c.workspace_id AND o.payload->>'objective_id' = o.objective_id)
                   AS objective_matches,
               a.analysis_version, a.status AS analysis_status, a.payload->>'status' AS payload_status,
               (a.payload->>'collection_id' = c.workspace_id AND a.payload->>'objective_id' = o.objective_id
                AND a.payload->>'analysis_version' = a.analysis_version::text) AS analysis_matches
        FROM chat_tool_calls t
        LEFT JOIN chat_conversations c ON c.conversation_id = t.session_id
        LEFT JOIN workspaces w ON w.workspace_id = c.workspace_id
        LEFT JOIN chat_messages m ON m.conversation_id = c.conversation_id
                                 AND m.message_id = t.assistant_message_id
        LEFT JOIN chat_conversations p ON p.conversation_id = c.parent_session_id
        LEFT JOIN chat_messages anchor ON anchor.conversation_id = p.conversation_id
                                      AND anchor.message_id = c.fork_message_id
        LEFT JOIN chat_messages pm ON pm.conversation_id = p.conversation_id AND pm.position = m.position
        LEFT JOIN chat_tool_calls pt ON pt.session_id = p.conversation_id
                                    AND pt.assistant_message_id = pm.message_id AND pt.position = t.position
        LEFT JOIN research_objectives o ON o.workspace_id = c.workspace_id
             AND o.objective_id = coalesce(t.result_data->>'objective_id', t.arguments->>'objective_id')
        LEFT JOIN objective_analyses a ON a.workspace_id = o.workspace_id AND a.objective_id = o.objective_id
             AND a.analysis_version::text = t.result_data->'analysis'->>'analysis_version'
        WHERE t.risk IN ('write', 'unknown') OR t.status IN ('approval_required', 'running', 'approved', 'requested')
             OR t.result_status IN ('unknown', 'needs_reconciliation')
        ORDER BY t.tool_call_id
    """
    records = []
    versions = set()
    with db.cursor(row_factory=dict_row) as cursor:
        by_id = {row["tool_call_id"]: row for row in cursor.execute(query)}
    for row in by_id.values():
        original = original_call(row, by_id)
        outcome = classify(original) if original else "needs_reconciliation"
        copied = original is not None and original is not row
        if copied and outcome in {"pending_approval", "needs_reconciliation", "candidate_creator_differs"}:
            # Copies of an undecided call confer no authority to execute it.
            outcome = "needs_reconciliation"
        if outcome.startswith("queued_analysis_"):
            versions.add((row["workspace_id"], row["objective_id"], row["analysis_version"]))
        records.append({
            **{key: row[key] for key in (
                "tool_call_id", "session_id", "workspace_id", "fork", "name", "risk", "status",
                "arguments_digest", "result_status", "objective_id", "analysis_version",
            )},
            **{key: row[key].isoformat() if row[key] else None
               for key in ("decided_at", "started_at", "finished_at")},
            "copied_from_call_id": original["tool_call_id"] if copied else None,
            "outcome": outcome,
        })
    counts = Counter(r["outcome"] for r in records)
    manual = [r["tool_call_id"] for r in records if r["outcome"] in {
        "needs_reconciliation", "pending_approval", "candidate_creator_differs",
    }]
    return {"calls": records, "counts": dict(counts), "distinct_queued_versions": len(versions),
            "fork_copies": sum(r["copied_from_call_id"] is not None for r in records),
            "requires_review": manual}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", help="Restored pre-retirement database name")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    with ExitStack() as stack:
        report = review(connect(stack, args.archive))
    with os.fdopen(os.open(args.report, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
        json.dump(report, stream, sort_keys=True, indent=2)
        stream.write("\n")
    print(json.dumps({"counts": report["counts"], "fork_copies": report["fork_copies"],
                      "distinct_queued_versions": report["distinct_queued_versions"],
                      "requires_review": len(report["requires_review"])}))
    return 2 if report["requires_review"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
