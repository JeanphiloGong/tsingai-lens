"""Retained evaluation and plan rows owned by the migration history.

The current application has no writers for these tables. Keep their physical
schema in Alembic metadata so a future revision cannot silently drop them.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from infra.persistence.postgres.base import Base


class EvaluationGoldSetORM(Base):
    __tablename__ = "evaluation_gold_sets"

    gold_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.workspace_id", ondelete="CASCADE"), index=True
    )
    version: Mapped[str] = mapped_column(String(64))
    target_layer: Mapped[str] = mapped_column(String(32))
    metric_profile: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EvaluationPredictionSnapshotORM(Base):
    __tablename__ = "evaluation_prediction_snapshots"
    __table_args__ = (Index("ix_evaluation_snapshots_workspace", "workspace_id", "fact_source"),)

    snapshot_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.workspace_id", ondelete="CASCADE")
    )
    target_layer: Mapped[str] = mapped_column(String(32))
    fact_source: Mapped[str] = mapped_column(String(64))
    system_context: Mapped[dict[str, Any]] = mapped_column(JSONB)
    artifact_counts: Mapped[dict[str, int]] = mapped_column(JSONB)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EvaluationRunORM(Base):
    __tablename__ = "evaluation_runs"
    __table_args__ = (Index("ix_evaluation_runs_workspace", "workspace_id", "created_at"),)

    evaluation_run_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.workspace_id", ondelete="CASCADE")
    )
    gold_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("evaluation_gold_sets.gold_id", ondelete="RESTRICT")
    )
    prediction_snapshot_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("evaluation_prediction_snapshots.snapshot_id", ondelete="RESTRICT")
    )
    target_layer: Mapped[str] = mapped_column(String(32))
    fact_source: Mapped[str] = mapped_column(String(64))
    metric_profile: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(64))
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB)
    scores: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    failures: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ObjectiveExperimentPlanORM(Base):
    __tablename__ = "objective_experiment_plans"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "objective_id"],
            ["research_objectives.workspace_id", "research_objectives.objective_id"],
            name="fk_objective_experiment_plans_objective", ondelete="CASCADE",
        ),
    )

    plan_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    objective_id: Mapped[str] = mapped_column(String(128), index=True)
    title: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(64))
    source_message_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("chat_messages.message_id", ondelete="RESTRICT")
    )
    source_links: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    plan_version: Mapped[int] = mapped_column(Integer, server_default="1")
    parent_plan_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("objective_experiment_plans.plan_id", ondelete="RESTRICT"), unique=True
    )
    structured_plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by: Mapped[str | None] = mapped_column(String(64))
    updated_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
