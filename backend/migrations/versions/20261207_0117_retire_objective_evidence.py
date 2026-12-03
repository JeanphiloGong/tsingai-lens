"""Keep fixed experiment graphs and retire Objective Evidence snapshots."""

from hashlib import sha1

from alembic import op
import sqlalchemy as sa


revision = "20261207_0117"
down_revision = "20261206_0116"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("chat_conversations_work_item_unique", table_name="chat_conversations")
    op.create_index("ix_chat_model_calls_work_item_id", "chat_model_calls", ["work_item_id"])
    # Selections pin actual experiment revisions. The graph writer can also
    # publish a scientific abstention with no selections.
    op.execute("""
        DELETE FROM objective_analyses a
        WHERE a.payload->>'scientific_record_source' IS DISTINCT FROM 'experiment_graph'
          AND NOT EXISTS (
            SELECT 1 FROM objective_experiment_selection s
            WHERE (s.workspace_id, s.objective_id, s.analysis_version) =
                  (a.workspace_id, a.objective_id, a.analysis_version)
          )
    """)
    op.execute("""
        UPDATE objective_analyses
        SET payload = (payload - 'evidence_records' - 'paper_contributions' - 'findings'
                               - 'document_evidence_checkpoints')
                    || '{"scientific_record_source": "experiment_graph"}'::jsonb
    """)
    # Never make a previously unpublished version visible. If a removed
    # publication has a surviving predecessor, point back to that version.
    for field in ("active_analysis_version", "published_analysis_version"):
        published = "AND a.status = 'succeeded'" if field.startswith("published") else ""
        op.execute(f"""
            UPDATE research_objectives o SET payload = jsonb_set(
                payload, '{{{field}}}', COALESCE((
                    SELECT to_jsonb(max(a.analysis_version)) FROM objective_analyses a
                    WHERE a.workspace_id = o.workspace_id AND a.objective_id = o.objective_id
                      AND a.analysis_version <= (o.payload->>'{field}')::integer {published}
                ), 'null'::jsonb)
            ) WHERE o.payload->>'{field}' IS NOT NULL
        """)
    op.execute("""
        UPDATE research_objectives o
        SET payload = payload - 'parent_objective_id' - 'parent_analysis_version' - 'derivation_basis'
        WHERE payload->>'parent_analysis_version' IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM objective_analyses a WHERE a.workspace_id = o.workspace_id
              AND a.objective_id = o.payload->>'parent_objective_id'
              AND a.analysis_version = (o.payload->>'parent_analysis_version')::integer
        )
    """)
    op.execute("""
        UPDATE research_objectives o SET payload = jsonb_set(payload, '{derivation_basis}', COALESCE((
            SELECT jsonb_agg(basis ORDER BY ord) FROM jsonb_array_elements(o.payload->'derivation_basis')
                WITH ORDINALITY AS b(basis, ord)
            JOIN finding f ON f.workspace_id = o.workspace_id
                AND f.objective_id = o.payload->>'parent_objective_id'
                AND f.analysis_version = (o.payload->>'parent_analysis_version')::integer
                AND f.finding_id = basis->>'reference_id'
            WHERE basis->>'kind' = 'finding'
        ), '[]'::jsonb)) WHERE jsonb_typeof(payload->'derivation_basis') = 'array'
    """)

    op.execute("""
        UPDATE research_work_items w
        SET current_stage = CASE WHEN EXISTS (
                SELECT 1 FROM research_work_item_revisions r
                JOIN paper_experiment p ON p.id::text = r.revision_id
                JOIN documents d ON d.document_id = p.document_id
                WHERE r.work_item_id = w.work_item_id AND r.revision_kind = 'paper_experiment'
                  AND r.role = 'output' AND d.workspace_id = w.workspace_id
                  AND w.document_ids ? d.document_id
            ) THEN 'selecting_experiments' ELSE 'reconstructing_experiments' END,
            revision = revision + 1, updated_at = now(),
            status = CASE WHEN blocked_reason IN ('research_evidence_insufficient', 'research_inputs_insufficient')
                          THEN 'active' ELSE status END,
            blocked_reason = CASE WHEN blocked_reason IN ('research_evidence_insufficient', 'research_inputs_insufficient') THEN NULL ELSE blocked_reason END
        WHERE current_stage = 'validating_evidence'
           OR (current_stage = 'comparing_results' AND EXISTS (
              SELECT 1 FROM research_work_item_revisions r WHERE r.work_item_id = w.work_item_id
                AND r.revision_kind = 'objective_evidence'
           ))
    """)
    for role in ("input", "output"):
        field = f"{role}_revision_ids"
        op.execute(f"""
            UPDATE research_work_items w SET {field} = COALESCE((
                SELECT jsonb_agg(val ORDER BY ord) FROM jsonb_array_elements_text(w.{field})
                    WITH ORDINALITY t(val, ord)
                WHERE NOT EXISTS (
                    SELECT 1 FROM research_work_item_revisions r WHERE r.work_item_id = w.work_item_id
                      AND r.role = '{role}' AND r.revision_kind = 'objective_evidence' AND r.revision_id = val
                ) OR EXISTS (
                    SELECT 1 FROM research_work_item_revisions r WHERE r.work_item_id = w.work_item_id
                      AND r.role = '{role}' AND r.revision_kind <> 'objective_evidence' AND r.revision_id = val
                )
            ), '[]'::jsonb) WHERE EXISTS (
                SELECT 1 FROM research_work_item_revisions r WHERE r.work_item_id = w.work_item_id
                  AND r.role = '{role}' AND r.revision_kind = 'objective_evidence'
            )
        """)
    op.execute("DELETE FROM research_work_item_revisions WHERE revision_kind = 'objective_evidence'")
    _migrate_plan_sources()
    op.drop_table("finding_curation_records")
    op.drop_table("finding_feedback_records")
    op.drop_table("objective_analysis_legacy_checkpoints")


def _migrate_plan_sources() -> None:
    db = op.get_bind()
    # Reproduce the old projection's exact ID for a selected measurement or
    # comparison. Free-standing excerpts cannot identify a selection.
    selections = {}
    for kind in ("measurement", "comparison"):
        rows = db.execute(sa.text(f"""
            SELECT s.workspace_id, s.objective_id, s.selection_id, m.{kind}_key
            FROM objective_experiment_selection s JOIN selection_{kind} m USING (selection_id)
        """))
        for workspace, objective, selection, key in rows:
            digest = sha1(f"{selection}\x1f{kind}\x1f{key}".encode()).hexdigest()[:24]
            selections[workspace, objective, f"experiment-evidence-{digest}"] = selection

    plans = sa.Table("objective_experiment_plans", sa.MetaData(), autoload_with=db)
    for row in db.execute(sa.select(plans)).mappings():
        structured = row["structured_plan"]
        metadata = dict(row["metadata_json"] or {})
        links = [link for link in row["source_links"] if link.get("kind") == "document"]
        changed = links != row["source_links"]
        lost_basis = changed
        for key in ("source_findings", "source_validity", "source_validity_reasons", "review_gate"):
            if key in metadata:
                del metadata[key]
                changed = True
        for variable in (structured or {}).get("variables", ()):
            if "basis_evidence_ids" not in variable:
                continue
            changed = True
            ids = variable.pop("basis_evidence_ids")
            mapped = [selections.get((row["workspace_id"], row["objective_id"], ref)) for ref in ids]
            variable["basis_selection_ids"] = list(dict.fromkeys(value for value in mapped if value))
            if variable["basis"] == "literature_derived" and (not mapped or None in mapped):
                variable["basis"] = "expert_selection_required"
                lost_basis = True
        if changed:
            status = "draft" if lost_basis and row["status"] == "ready_for_review" else row["status"]
            db.execute(plans.update().where(plans.c.plan_id == row["plan_id"]).values(
                structured_plan=structured, metadata_json=metadata, source_links=links, status=status,
            ))


def downgrade() -> None:
    raise RuntimeError("Restore a backup to recover discarded Objective Evidence snapshots.")
