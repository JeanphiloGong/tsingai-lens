"""Preserve historical Objective records before retiring legacy evidence storage."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from hashlib import sha1, sha256
import json

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261207_0117"
down_revision = "20261206_0116"
branch_labels = None
depends_on = None

_ARCHIVE_TABLE = "objective_legacy_archive"
_ARCHIVE_REASON = (
    "Preserve the complete historical Objective record before Objective Evidence "
    "retirement and source-link rewriting."
)


def _jsonable(value: object) -> object:
    """Convert database values into deterministic JSON values."""

    return json.loads(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=lambda item: (
                item.astimezone(UTC).isoformat()
                if isinstance(item, datetime) and item.tzinfo is not None
                else item.isoformat() if isinstance(item, date) else str(item)
            ),
        )
    )


def _payload_digest(payload: Mapping[str, object]) -> tuple[dict[str, object], str]:
    normalized = _jsonable(dict(payload))
    assert isinstance(normalized, dict)
    encoded = json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return normalized, sha256(encoded).hexdigest()


def _bounded_key(value: object) -> str:
    text = str(value)
    if len(text) <= 255:
        return text
    return f"{text[:190]}:{sha256(text.encode('utf-8')).hexdigest()}"


def _owner_column(table: sa.Table) -> sa.Column:
    column = table.c.get("workspace_id")
    if column is None:
        column = table.c.get("collection_id")
    if column is None:
        raise RuntimeError(f"{table.name} has no workspace owner column")
    return column


def _create_archive_table(bind: sa.Connection) -> sa.Table:
    inspector = sa.inspect(bind)
    if _ARCHIVE_TABLE not in inspector.get_table_names():
        op.create_table(
            _ARCHIVE_TABLE,
            sa.Column(
                "id",
                sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
                primary_key=True,
                autoincrement=True,
            ),
            sa.Column("workspace_id", sa.String(64), nullable=False),
            sa.Column("objective_id", sa.String(128), nullable=False),
            sa.Column("source_table", sa.String(128), nullable=False),
            sa.Column("record_kind", sa.String(64), nullable=False),
            sa.Column("record_key", sa.String(255), nullable=False),
            sa.Column(
                "record_payload",
                sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
                nullable=False,
            ),
            sa.Column("payload_digest", sa.String(64), nullable=False),
            sa.Column("archive_reason", sa.Text(), nullable=False),
            sa.Column("source_migration_revision", sa.String(32), nullable=False),
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=False),
            # Candidate rediscovery can replace an Objective. Its archive is
            # still scoped to the Workspace and follows explicit Workspace deletion.
            sa.ForeignKeyConstraint(
                ["workspace_id"], ["workspaces.workspace_id"],
                name="fk_objective_legacy_archive_workspace", ondelete="CASCADE",
            ),
            sa.UniqueConstraint(
                "workspace_id",
                "objective_id",
                "record_kind",
                "record_key",
                name="uq_objective_legacy_archive_record",
            ),
        )
        op.create_index(
            "ix_objective_legacy_archive_objective",
            _ARCHIVE_TABLE,
            ["workspace_id", "objective_id"],
        )
    return sa.Table(_ARCHIVE_TABLE, sa.MetaData(), autoload_with=bind)


def _archive_record(
    bind: sa.Connection,
    archive: sa.Table,
    *,
    workspace_id: str,
    objective_id: str,
    source_table: str,
    record_kind: str,
    record_key: object,
    payload: Mapping[str, object],
) -> None:
    normalized, digest = _payload_digest(payload)
    key = _bounded_key(record_key)
    existing = bind.execute(
        sa.select(archive.c.payload_digest, archive.c.record_payload, archive.c.source_table).where(
            archive.c.workspace_id == workspace_id,
            archive.c.objective_id == objective_id,
            archive.c.record_kind == record_kind,
            archive.c.record_key == key,
        )
    ).one_or_none()
    if existing is not None:
        if (existing.payload_digest != digest or existing.source_table != source_table
                or existing.record_payload != normalized):
            raise RuntimeError(
                "Objective archive identity has changed: "
                f"{workspace_id}/{objective_id}/{record_kind}/{key}"
            )
        return
    bind.execute(
        archive.insert().values(
            workspace_id=workspace_id,
            objective_id=objective_id,
            source_table=source_table,
            record_kind=record_kind,
            record_key=key,
            record_payload=normalized,
            payload_digest=digest,
            archive_reason=_ARCHIVE_REASON,
            source_migration_revision=revision,
            archived_at=sa.func.now(),
        )
    )


def _archive_objective_tables(bind: sa.Connection, archive: sa.Table) -> None:
    metadata = sa.MetaData()
    objectives = sa.Table("research_objectives", metadata, autoload_with=bind)
    analyses = sa.Table("objective_analyses", metadata, autoload_with=bind)

    objective_rows = tuple(bind.execute(sa.select(objectives)).mappings())
    objective_ids = {
        (str(row[_owner_column(objectives).name]), str(row[objectives.c.objective_id]))
        for row in objective_rows
    }
    for row in objective_rows:
        payload = dict(row)
        workspace_id = str(payload[_owner_column(objectives).name])
        objective_id = str(payload[objectives.c.objective_id.name])
        _archive_record(
            bind,
            archive,
            workspace_id=workspace_id,
            objective_id=objective_id,
            source_table=objectives.name,
            record_kind="objective",
            record_key=objective_id,
            payload=payload,
        )

    for row in bind.execute(sa.select(analyses)).mappings():
        payload = dict(row)
        workspace_id = str(payload[_owner_column(analyses).name])
        objective_id = str(payload[analyses.c.objective_id.name])
        if (workspace_id, objective_id) not in objective_ids:
            raise RuntimeError("Objective analysis has no matching Objective owner")
        _archive_record(
            bind,
            archive,
            workspace_id=workspace_id,
            objective_id=objective_id,
            source_table=analyses.name,
            record_kind="objective_analysis",
            record_key=payload[analyses.c.analysis_version.name],
            payload=payload,
        )

    _archive_rows_with_objective(
        bind,
        archive,
        "objective_analysis_legacy_checkpoints",
        "objective_checkpoint",
        "id",
    )
    _archive_rows_with_objective(
        bind,
        archive,
        "finding_curation_records",
        "finding_curation",
        "curation_id",
    )
    _archive_rows_with_objective(
        bind,
        archive,
        "finding_feedback_records",
        "finding_feedback",
        "feedback_id",
    )
    _archive_rows_with_objective(
        bind,
        archive,
        "objective_experiment_plans",
        "experiment_plan",
        "plan_id",
    )
    _archive_work_items(bind, archive)


def _archive_rows_with_objective(
    bind: sa.Connection,
    archive: sa.Table,
    table_name: str,
    record_kind: str,
    key_column: str,
) -> None:
    table = sa.Table(table_name, sa.MetaData(), autoload_with=bind)
    owner = _owner_column(table)
    if table.c.get("objective_id") is None:
        raise RuntimeError(f"{table_name} has no Objective owner")
    key = table.c.get(key_column)
    if key is None:
        raise RuntimeError(f"{table_name} has no {key_column} column")
    for row in bind.execute(sa.select(table)).mappings():
        payload = dict(row)
        _archive_record(
            bind,
            archive,
            workspace_id=str(payload[owner.name]),
            objective_id=str(payload[table.c.objective_id.name]),
            source_table=table_name,
            record_kind=record_kind,
            record_key=payload[key.name],
            payload=payload,
        )


def _archive_work_items(bind: sa.Connection, archive: sa.Table) -> None:
    tables = set(sa.inspect(bind).get_table_names())
    if "research_work_items" not in tables:
        return
    metadata = sa.MetaData()
    work_items = sa.Table("research_work_items", metadata, autoload_with=bind)
    work_item_rows = {
        str(row[work_items.c.work_item_id.name]): dict(row)
        for row in bind.execute(sa.select(work_items)).mappings()
        if row[work_items.c.objective_id.name] is not None
    }
    for payload in work_item_rows.values():
        _archive_record(
            bind,
            archive,
            workspace_id=str(payload[work_items.c.workspace_id.name]),
            objective_id=str(payload[work_items.c.objective_id.name]),
            source_table=work_items.name,
            record_kind="work_item",
            record_key=payload[work_items.c.work_item_id.name],
            payload=payload,
        )

    if "research_work_item_revisions" not in tables:
        return
    revisions = sa.Table(
        "research_work_item_revisions", metadata, autoload_with=bind
    )
    for row in bind.execute(
        sa.select(revisions).where(
            revisions.c.revision_kind == "objective_evidence"
        )
    ).mappings():
        payload = dict(row)
        work_item = work_item_rows.get(str(payload[revisions.c.work_item_id.name]))
        if work_item is None:
            raise RuntimeError("Cannot retire an evidence revision without an Objective owner")
        _archive_record(
            bind,
            archive,
            workspace_id=str(work_item[work_items.c.workspace_id.name]),
            objective_id=str(work_item[work_items.c.objective_id.name]),
            source_table=revisions.name,
            record_kind="work_item_revision",
            record_key="\x1f".join(
                str(payload[column])
                for column in (
                    revisions.c.work_item_id.name,
                    revisions.c.stage.name,
                    revisions.c.revision_kind.name,
                    revisions.c.revision_id.name,
                    revisions.c.role.name,
                )
            ),
            payload=payload,
        )


def upgrade() -> None:
    bind = op.get_bind()
    archive = _create_archive_table(bind)
    _archive_objective_tables(bind, archive)

    op.drop_index("chat_conversations_work_item_unique", table_name="chat_conversations")
    op.create_index(
        "ix_chat_model_calls_work_item_id", "chat_model_calls", ["work_item_id"]
    )
    # A fixed Selection identifies an experiment-backed authored snapshot.
    # An excerpt alone never establishes that relationship.
    op.execute(
        """
        UPDATE objective_analyses AS a
        SET payload = (payload - 'evidence_records' - 'paper_contributions' - 'findings'
                               - 'document_evidence_checkpoints')
                    || '{"scientific_record_source": "experiment_graph"}'::jsonb
        WHERE payload->>'scientific_record_source' = 'experiment_graph'
           OR (payload->>'scientific_record_source' = 'authored_snapshot' AND EXISTS (
                SELECT 1 FROM objective_experiment_selection s
                WHERE (s.workspace_id, s.objective_id, s.analysis_version)
                    = (a.workspace_id, a.objective_id, a.analysis_version)
           ))
        """
    )
    # No version was deleted. Never replace a missing pointer with an
    # unrelated successful or abstained version.
    if bind.scalar(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM research_objectives o
            CROSS JOIN (VALUES ('active_analysis_version'), ('published_analysis_version')) f(name)
            LEFT JOIN objective_analyses a ON a.workspace_id = o.workspace_id
                AND a.objective_id = o.objective_id
                AND a.analysis_version = (o.payload->>f.name)::integer
            WHERE o.payload->>f.name IS NOT NULL AND (a.analysis_version IS NULL
                OR (f.name = 'published_analysis_version' AND a.status <> 'succeeded'))
        )
    """)):
        raise RuntimeError("Review broken Objective version pointers before retirement")
    op.execute(
        """
        UPDATE research_objectives o
        SET payload = payload - 'parent_objective_id' - 'parent_analysis_version' - 'derivation_basis'
        WHERE payload->>'parent_analysis_version' IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM objective_analyses a WHERE a.workspace_id = o.workspace_id
              AND a.objective_id = o.payload->>'parent_objective_id'
              AND a.analysis_version = (o.payload->>'parent_analysis_version')::integer
        )
        """
    )
    op.execute(
        """
        UPDATE research_objectives o SET payload = jsonb_set(payload, '{derivation_basis}', COALESCE((
            SELECT jsonb_agg(basis ORDER BY ord) FROM jsonb_array_elements(o.payload->'derivation_basis')
                WITH ORDINALITY AS b(basis, ord)
            JOIN finding f ON f.workspace_id = o.workspace_id
                AND f.objective_id = o.payload->>'parent_objective_id'
                AND f.analysis_version = (o.payload->>'parent_analysis_version')::integer
                AND f.finding_id = basis->>'reference_id'
            WHERE basis->>'kind' = 'finding'
        ), '[]'::jsonb)) WHERE jsonb_typeof(payload->'derivation_basis') = 'array'
        """
    )

    op.execute(
        """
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
        """
    )
    for role in ("input", "output"):
        field = f"{role}_revision_ids"
        op.execute(
            f"""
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
            """
        )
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
        rows = db.execute(
            sa.text(
                f"""
                SELECT s.workspace_id, s.objective_id, s.selection_id, m.{kind}_key
                FROM objective_experiment_selection s JOIN selection_{kind} m USING (selection_id)
                """
            )
        )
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
        for key in (
            "source_findings",
            "source_validity",
            "source_validity_reasons",
            "review_gate",
        ):
            if key in metadata:
                del metadata[key]
                changed = True
        for variable in (structured or {}).get("variables", ()):
            if "basis_evidence_ids" not in variable:
                continue
            changed = True
            ids = variable.pop("basis_evidence_ids")
            mapped = [
                selections.get((row["workspace_id"], row["objective_id"], ref))
                for ref in ids
            ]
            variable["basis_selection_ids"] = list(dict.fromkeys(value for value in mapped if value))
            if variable["basis"] == "literature_derived" and (not mapped or None in mapped):
                variable["basis"] = "expert_selection_required"
                lost_basis = True
        if changed:
            status = "draft" if lost_basis and row["status"] == "ready_for_review" else row["status"]
            db.execute(
                plans.update()
                .where(plans.c.plan_id == row["plan_id"])
                .values(
                    structured_plan=structured,
                    metadata_json=metadata,
                    source_links=links,
                    status=status,
                )
            )


def downgrade() -> None:
    raise RuntimeError(
        "Restore a backup to recover retired Objective Evidence records and the "
        "objective_legacy_archive."
    )
