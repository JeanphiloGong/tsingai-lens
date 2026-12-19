"""Compare restored Lens PostgreSQL databases in read-only transactions.

Use PG* connection settings for the isolated server. Pass database names only.
No record content, filenames, user IDs or credentials are written to reports.
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import UTC, datetime
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re

import psycopg
from psycopg import sql


# These physical tables are recoverable from the verified b71000000006 dump.
RETIRED = {
    "analysis_jobs", "chat_tool_calls", "feedback_export_members", "feedback_dataset_exports",
    "feedback_export_previews", "feedback_sample_actions", "feedback_sample_revisions",
    "feedback_dataset_samples", "feedback_dataset_migration_runs", "feedback_datasets",
    "feedback_dataset_snapshots", "feedback_review_decisions", "feedback_annotations",
    "feedback_cases", "feedback_analysis_results", "feedback_signal_analysis_results",
    "tool_failure_analysis_results", "pipeline_runs", "finding_curation_records",
    "finding_feedback_records", "objective_analysis_legacy_checkpoints",
}
ARCHIVED_COLUMNS = {
    "workspaces": {"agent_default_permission"},
    "documents": {"stored_filename"},
    "chat_conversations": {"response_snapshot", "operation_permission", "root_session_id",
                           "parent_session_id", "fork_message_id", "fork_position", "fork_content"},
    "chat_messages": {"position", "tool_requests", "tool_call_id", "tool_result"},
    "objective_analyses": {"heartbeat_at", "lease_expires_at", "lease_version", "worker_id"},
}
RENAMES = {"collections": "workspaces", "chat_sessions": "chat_conversations"}


def connect(stack: ExitStack, name: str):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise ValueError("Expected a database name")
    db = stack.enter_context(psycopg.connect(dbname=name))
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    db.execute("SET LOCAL TIME ZONE 'UTC'")
    db.execute("SET LOCAL search_path TO public, pg_catalog")
    return db


def schema(db):
    return dict(db.execute("""
        SELECT table_name, array_agg(column_name::text ORDER BY column_name)
        FROM information_schema.columns JOIN information_schema.tables
            USING (table_catalog, table_schema, table_name)
        WHERE table_schema = 'public' AND table_type = 'BASE TABLE' GROUP BY table_name
    """).fetchall())


def signature(db, table, fields, *, filter_sql=sql.SQL("")):
    # Hash full projected rows on the server, including nulls, IDs, JSON and
    # timestamps. Ordering *digests* preserves multiplicity without sorting blobs.
    projection = sql.SQL(", ").join(fields)
    query = sql.SQL("""
        SELECT sha256(convert_to(to_jsonb(projected)::text, 'UTF8')) AS digest
        FROM (SELECT {} FROM {} {}) AS projected ORDER BY digest
    """).format(projection, sql.Identifier(table), filter_sql)
    total = sha256()
    count = 0
    with db.cursor(name="verify_rows") as cursor:
        cursor.execute(query)
        for (digest,) in cursor:
            total.update(digest)
            count += 1
    return {"rows": count, "sha256": total.hexdigest()}


def column_name(table, name, mode):
    if mode == "intermediate":
        if name == "collection_id":
            return "workspace_id"
        if name == "session_id" and table in {"chat_sessions", "chat_messages", "chat_message_feedback"}:
            return "conversation_id"
    if mode == "cutover" and table == "documents" and name == "original_filename":
        return "filename"
    return name


def compare(source, target, mode):
    before, after = schema(source), schema(target)
    errors = []
    if not before or not after:
        raise ValueError("Both databases must contain public tables")
    report = {"mode": mode, "tables": {}, "errors": errors}
    if mode in {"intermediate", "cutover", "pipeline"}:
        revisions = [db.execute("SELECT version_num FROM alembic_version").fetchall() for db in (source, target)]
        required = {
            "intermediate": ("20261118_0103", "b71000000006"),
            "pipeline": ("b71000000006", "20261211_0121"),
            "cutover": ("b71000000006", "20261219_0130"),
        }[mode]
        if revisions != [[(revision,)] for revision in required]:
            raise ValueError("Unexpected source or target Alembic revision")
        report["revisions"] = required
    if mode == "pipeline":
        before = {"pipeline_runs": before["pipeline_runs"]}
    if mode == "users":
        revisions = [db.execute("SELECT version_id FROM goose_db_version ORDER BY id DESC LIMIT 1").fetchone()[0] for db in (source, target)]
        if revisions != [5, 6]:
            raise ValueError("Expected Goose 5 to 6")
        report["revisions"] = revisions
        if target.execute("""
            SELECT count(*) FROM group_permissions WHERE group_code = 'publisher'
            AND permission_code IN ('training_data.read', 'training_data.export')
        """).fetchone()[0] != 2:
            errors.append("missing_publisher_grants")
    if mode == "restore" and before != after:
        errors.append("schema_columns_changed")
    for table, columns in sorted(before.items()):
        current = RENAMES.get(table, table) if mode == "intermediate" else table
        entry = report["tables"][table] = {}
        entry["original"] = signature(source, table, map(sql.Identifier, columns))
        if mode == "cutover" and table in {"agent_tasks", "agent_operations"}:
            if entry["original"]["rows"]:
                errors.append(f"expected_pre_backfill_archive:{table}")
            entry["generated"] = True
            continue
        if mode == "cutover" and table in RETIRED:
            entry["retained_in"] = "intermediate"
            continue
        if current not in after:
            errors.append(f"missing_table:{table}")
            continue
        if mode != "restore" and table in {"alembic_version", "goose_db_version"}:
            entry["revision_table"] = True
            continue
        excluded = set()
        if mode == "cutover":
            excluded.update(ARCHIVED_COLUMNS.get(table, ()))
            if table == "chat_conversations":
                excluded.update(("current_message_id", "path_revision", "forked_from_message_id"))
            if table == "chat_messages":
                excluded.update(("parent_message_id", "produced_by_task_id", "operation_id"))
            if table == "chat_model_calls":
                excluded.update(("task_id", "sequence"))
        if excluded:
            entry["transformed_or_archived"] = sorted(excluded)
        old, new = [], []
        for name in columns:
            if name in excluded:
                continue
            dest = column_name(table, name, mode)
            if dest not in after[current]:
                errors.append(f"missing_column:{current}.{dest}")
                continue
            expr = sql.Identifier(name)
            if mode == "cutover" and table == "objective_analyses" and name == "payload":
                expr = sql.SQL("""CASE WHEN payload->>'scientific_record_source' = 'experiment_graph'
                    THEN payload - 'evidence_records' - 'paper_contributions' - 'findings'
                        - 'document_evidence_checkpoints' ELSE payload END AS payload""")
            old.append(expr)
            new.append(sql.SQL("{} AS {}").format(sql.Identifier(dest), sql.Identifier(name)))
        if not old:
            errors.append(f"no_comparable_fields:{table}")
            continue
        expected = signature(source, table, old) if excluded or (
            mode == "cutover" and table == "objective_analyses"
        ) else entry["original"]
        where = sql.SQL("")
        if mode == "users" and table in {"permissions", "group_permissions"}:
            code = "code" if table == "permissions" else "permission_code"
            original = [row[0] for row in source.execute(
                sql.SQL("SELECT {} FROM permissions").format(sql.Identifier("code"))
            )]
            added = sorted({"training_data.read", "training_data.export"}.difference(original))
            if added:
                where = sql.SQL("WHERE NOT ({} = ANY({}::text[]) {})").format(
                    sql.Identifier(code), sql.Literal(added),
                    sql.SQL("AND group_code = 'publisher'") if table == "group_permissions" else sql.SQL(""),
                )
        actual = signature(target, current, new, filter_sql=where)
        entry["compared"] = actual
        if expected != actual:
            errors.append(f"row_mismatch:{table}")
    return report


def check_resources(db, root: Path):
    root = root.resolve(strict=True)
    failed = count = 0
    for workspace, key, length, digest in db.execute(
        "SELECT workspace_id, storage_key, size_bytes, sha256 FROM documents"
    ):
        count += 1
        path = root / key
        if (Path(key).parts[:2] != (workspace, "input") or ".." in Path(key).parts
                or path.resolve() != path or not path.is_file() or path.stat().st_size != length):
            failed += 1
            continue
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                failed += 1
    return {"documents": count, "failures": failed}


def check_cutover(source, target, report):
    checks = report["checks"] = {}
    # These expressions compare the historical physical order with the new
    # selected path and reconstruct the key of each archived Objective row.
    for name, table, old, new in (
        ("parents", "chat_messages",
         "message_id, lag(message_id) OVER (PARTITION BY conversation_id ORDER BY position) AS parent_message_id",
         "message_id, parent_message_id"),
        ("paths", "chat_conversations",
         "conversation_id, (SELECT message_id FROM chat_messages m WHERE m.conversation_id = chat_conversations.conversation_id ORDER BY position DESC LIMIT 1) AS current_message_id, fork_message_id AS forked_from_message_id",
         "conversation_id, current_message_id, forked_from_message_id"),
        ("policy", "workspaces",
         """workspace_id, CASE WHEN agent_default_permission->>'mode' = 'read_only'
              OR EXISTS (SELECT 1 FROM chat_conversations c WHERE c.workspace_id = workspaces.workspace_id
                         AND c.operation_permission->>'mode' = 'read_only')
              THEN 'read_only' ELSE 'confirm' END AS mode""",
         "workspace_id, agent_permission_mode AS mode"),
        ("preparations", "document_preparations",
         "document_id, (SELECT status FROM documents d WHERE d.document_id = document_preparations.document_id) AS status, COALESCE(NULLIF(profile_json->>'profile_fingerprint',''), source_fingerprint) AS fingerprint",
         "document_id, status, COALESCE(preparation_fingerprint, NULLIF(profile_json->>'profile_fingerprint',''), source_fingerprint) AS fingerprint"),
    ):
        expected = signature(source, table, [sql.SQL(old)])
        checks[name] = signature(target, table, [sql.SQL(new)])
        if expected != checks[name]:
            report["errors"].append(f"changed:{name}")
    for table, kind, key in (
        ("research_objectives", "objective", "objective_id"),
        ("objective_analyses", "objective_analysis", "analysis_version"),
        ("objective_analysis_legacy_checkpoints", "objective_checkpoint", "id"),
        ("objective_experiment_plans", "experiment_plan", "plan_id"),
        ("finding_feedback_records", "finding_feedback", "feedback_id"),
        ("finding_curation_records", "finding_curation", "curation_id"),
    ):
        expected = {}
        for (row,) in source.execute(sql.SQL("SELECT to_jsonb(t) FROM {} t").format(sql.Identifier(table))):
            # PostgreSQL formats fractional timestamps with trailing zeroes removed.
            for field in ("created_at", "updated_at", "heartbeat_at", "lease_expires_at"):
                if row.get(field):
                    row[field] = datetime.fromisoformat(row[field]).isoformat()
            expected[row["workspace_id"], row["objective_id"], str(row[key])] = row
        valid = 0
        for workspace, objective, identity, record, digest, origin in target.execute("""
            SELECT workspace_id, objective_id, record_key, record_payload, payload_digest, source_table
            FROM objective_legacy_archive WHERE record_kind = %s
        """, (kind,)):
            payload = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            original = expected.pop((workspace, objective, identity), None)
            if isinstance(record, dict):
                for field in ("created_at", "updated_at", "heartbeat_at", "lease_expires_at"):
                    if record.get(field):
                        stamp = datetime.fromisoformat(record[field])
                        if stamp.tzinfo is not None:
                            record[field] = stamp.astimezone(UTC).isoformat()
            if origin != table or record != original or sha256(payload.encode()).hexdigest() != digest:
                report["errors"].append(f"archive_mismatch:{kind}")
            else:
                valid += 1
        checks[kind] = valid
        if expected:
            report["errors"].append(f"missing_archive:{kind}")
    checks["invalid_constraints"] = target.execute("""
        SELECT count(*) FROM pg_constraint WHERE connamespace = 'public'::regnamespace
        AND contype IN ('c','f') AND NOT convalidated
    """).fetchone()[0]
    if checks["invalid_constraints"]:
        report["errors"].append("unvalidated_constraints")


def check_backfill(source, target, report, backfill):
    # Compare the first backfill report with actual durable identities. An
    # unresolved call must still have exactly one original in the archive.
    checks = report["checks"]
    for kind, query, key in (
        ("tasks", "SELECT task_id FROM agent_tasks", "created_task_ids"),
        ("operations", "SELECT operation_id FROM agent_operations", "created_operation_ids"),
        ("linked_calls", "SELECT call_id FROM chat_model_calls WHERE task_id IS NOT NULL", "linked_model_call_ids"),
        ("unlinked_calls", "SELECT call_id FROM chat_model_calls WHERE task_id IS NULL", "unlinked_model_call_ids"),
    ):
        actual = sorted(row[0] for row in target.execute(query))
        checks[kind] = len(actual)
        if actual != sorted(backfill[key]):
            report["errors"].append(f"backfill_mismatch:{kind}")
    old_calls = dict(source.execute("""
        SELECT tool_call_id, (assistant_message_id, name, arguments_digest)::text FROM chat_tool_calls
    """).fetchall())
    new_calls = dict(target.execute("""
        SELECT tool_call_id, (assistant_message_id, name, arguments_digest)::text FROM agent_operations
    """).fetchall())
    if (len(old_calls) != report["tables"]["chat_tool_calls"]["original"]["rows"]
            or len(new_calls) != checks["operations"]
            or any(old_calls.get(call) != value for call, value in new_calls.items())
            or sorted(old_calls.keys() - new_calls.keys()) != sorted(backfill["unlinked_tool_call_ids"])):
        report["errors"].append("tool_call_lineage_mismatch")
    checks["unlinked_tools"] = len(backfill["unlinked_tool_call_ids"])
    checks["invalid_links"] = target.execute("""
        SELECT (SELECT count(*) FROM chat_model_calls c
                LEFT JOIN agent_tasks t USING (task_id)
                LEFT JOIN chat_messages m ON m.message_id = c.response_message_id
                WHERE c.task_id IS NOT NULL AND (t.session_id IS DISTINCT FROM c.session_id
                    OR t.trigger_message_id IS DISTINCT FROM c.trigger_message_id
                    OR m.produced_by_task_id IS DISTINCT FROM c.task_id OR c.sequence IS NULL))
             + (SELECT count(*) FROM agent_tasks t LEFT JOIN chat_messages m ON m.message_id=t.final_message_id
                WHERE t.status <> 'completed' OR m.produced_by_task_id IS DISTINCT FROM t.task_id)
             + (SELECT count(*) FROM chat_message_feedback f JOIN chat_messages m USING(conversation_id,message_id)
                JOIN chat_conversations c USING(conversation_id) WHERE f.user_id <> c.user_id OR m.role <> 'assistant'
                   OR f.response_digest <> encode(sha256(convert_to(m.content, 'UTF8')), 'hex'))
    """).fetchone()[0]
    if checks["invalid_links"]:
        report["errors"].append("invalid_backfill_links")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("restore", "intermediate", "cutover", "pipeline", "users"))
    parser.add_argument("--backfill", type=Path, help="First Agent backfill JSON report")
    parser.add_argument("source")
    parser.add_argument("target")
    parser.add_argument("--workspaces", type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    if args.mode == "cutover" and (not args.backfill or not args.workspaces):
        parser.error("cutover needs --backfill and --workspaces")
    if args.source == args.target:
        parser.error("Choose two separate restored databases")
    with ExitStack() as stack:
        source, target = (connect(stack, name) for name in (args.source, args.target))
        report = compare(source, target, args.mode)
        if args.mode == "cutover":
            check_cutover(source, target, report)
            check_backfill(source, target, report, json.loads(args.backfill.read_text(encoding="utf-8")))
        if args.workspaces:
            report["resources"] = check_resources(target, args.workspaces)
            if report["resources"]["failures"]:
                report["errors"].append("resource_mismatch")
    with os.fdopen(os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        json.dump(report, out, sort_keys=True, indent=2)
        out.write("\n")
    print(json.dumps({"tables": len(report["tables"]), "errors": report["errors"],
                      "checks": report.get("checks"), "resources": report.get("resources")}))
    return 2 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
