"""Research objectives, analysis selections, comparison groups and follow-up plans."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from sqlalchemy import (
    BigInteger,
    JSON,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import (
    Mapped,
    mapped_column,
)
from infra.persistence.postgres.base import Base


_JSON_DOCUMENT = JSON().with_variant(JSONB(), "postgresql")


class ObjectiveResearchORM(Base):
    """One current ResearchObjective aggregate."""

    __tablename__ = "research_objectives"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.workspace_id"],
            name="fk_research_objectives_workspace",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "created_by_tool_call_id",
            name="uq_research_objectives_created_by_tool_call",
        ),
    )

    workspace_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    objective_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    origin: Mapped[str] = mapped_column(String(32), nullable=False)
    created_by_tool_call_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(_JSON_DOCUMENT, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ObjectiveAnalysisORM(Base):
    __tablename__ = "objective_analyses"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "objective_id"],
            ["research_objectives.workspace_id", "research_objectives.objective_id"],
            name="fk_objective_analyses_objective",
            ondelete="CASCADE",
        ),
    )

    workspace_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    objective_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    analysis_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(_JSON_DOCUMENT, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ObjectiveLegacyArchiveORM(Base):
    """Immutable JSON copy of records affected by Objective retirement."""

    __tablename__ = "objective_legacy_archive"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "objective_id",
            "record_kind",
            "record_key",
            name="uq_objective_legacy_archive_record",
        ),
        Index("ix_objective_legacy_archive_objective", "workspace_id", "objective_id"),
        ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.workspace_id"],
            name="fk_objective_legacy_archive_workspace", ondelete="CASCADE",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    objective_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_table: Mapped[str] = mapped_column(String(128), nullable=False)
    record_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    record_key: Mapped[str] = mapped_column(String(255), nullable=False)
    record_payload: Mapped[dict[str, Any]] = mapped_column(
        _JSON_DOCUMENT, nullable=False
    )
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    archive_reason: Mapped[str] = mapped_column(Text, nullable=False)
    source_migration_revision: Mapped[str] = mapped_column(String(32), nullable=False)
    archived_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ObjectiveExperimentSelectionORM(Base):
    __tablename__ = "objective_experiment_selection"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "objective_id", "analysis_version"],
            [
                "objective_analyses.workspace_id",
                "objective_analyses.objective_id",
                "objective_analyses.analysis_version",
            ],
            name="fk_selection_objective_analysis",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["revision_id"],
            ["paper_experiment.id"],
            name="fk_selection_paper_experiment_revision",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("selection_id", name="uq_selection_identity"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    selection_id: Mapped[str] = mapped_column(String(120), nullable=False)
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    objective_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    analysis_version: Mapped[int] = mapped_column(Integer, nullable=False)
    experiment_id: Mapped[str] = mapped_column(String(120), nullable=False)
    experiment_version: Mapped[int] = mapped_column(Integer, nullable=False)
    revision_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    outcome: Mapped[str] = mapped_column(String(300), nullable=False)
    missing_context_json: Mapped[list[str]] = mapped_column(
        _JSON_DOCUMENT, nullable=False
    )
    reasons_json: Mapped[list[str]] = mapped_column(_JSON_DOCUMENT, nullable=False)
    limitations_json: Mapped[list[str]] = mapped_column(_JSON_DOCUMENT, nullable=False)


class SelectionMeasurementORM(Base):
    __tablename__ = "selection_measurement"
    __table_args__ = (
        ForeignKeyConstraint(
            ["selection_id"],
            ["objective_experiment_selection.selection_id"],
            name="fk_selection_measurement_selection",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["revision_id", "measurement_key"],
            [
                "measurement_result.paper_experiment_id",
                "measurement_result.measurement_key",
            ],
            name="fk_selection_measurement_measurement",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "selection_id",
            "measurement_key",
            name="uq_selection_measurement_member",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    selection_id: Mapped[str] = mapped_column(String(120), nullable=False)
    revision_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    measurement_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    measurement_key: Mapped[str] = mapped_column(String(100), nullable=False)


class SelectionComparisonORM(Base):
    __tablename__ = "selection_comparison"
    __table_args__ = (
        ForeignKeyConstraint(
            ["selection_id"],
            ["objective_experiment_selection.selection_id"],
            name="fk_selection_comparison_selection",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["revision_id", "comparison_key"],
            [
                "experiment_comparison.paper_experiment_id",
                "experiment_comparison.comparison_key",
            ],
            name="fk_selection_comparison_comparison",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "selection_id",
            "comparison_key",
            name="uq_selection_comparison_member",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    selection_id: Mapped[str] = mapped_column(String(120), nullable=False)
    revision_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    comparison_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    comparison_key: Mapped[str] = mapped_column(String(100), nullable=False)


class ComparisonGroupORM(Base):
    __tablename__ = "comparison_group"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "objective_id", "analysis_version"],
            [
                "objective_analyses.workspace_id",
                "objective_analyses.objective_id",
                "objective_analyses.analysis_version",
            ],
            name="fk_comparison_group_objective_analysis",
            ondelete="CASCADE",
        ),
        UniqueConstraint("group_id", name="uq_comparison_group_identity"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    group_id: Mapped[str] = mapped_column(String(120), nullable=False)
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    objective_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    analysis_version: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(String(300), nullable=False)
    comparison_target: Mapped[str] = mapped_column(String(40), nullable=False)
    comparison_basis_json: Mapped[list[str]] = mapped_column(
        _JSON_DOCUMENT, nullable=False
    )
    normalizations_json: Mapped[list[dict[str, Any]]] = mapped_column(
        _JSON_DOCUMENT, nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    limitations_json: Mapped[list[str]] = mapped_column(_JSON_DOCUMENT, nullable=False)


class ComparisonGroupMemberORM(Base):
    __tablename__ = "comparison_group_member"
    __table_args__ = (
        ForeignKeyConstraint(
            ["group_id"],
            ["comparison_group.group_id"],
            name="fk_comparison_group_member_group",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["selection_id"],
            ["objective_experiment_selection.selection_id"],
            name="fk_comparison_group_member_selection",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "group_id",
            "selection_id",
            name="uq_comparison_group_member_identity",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    group_id: Mapped[str] = mapped_column(String(120), nullable=False)
    selection_id: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    comparability: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)


__all__ = [
    "ObjectiveAnalysisORM",
    "ObjectiveResearchORM",
    "ObjectiveExperimentSelectionORM",
    "SelectionComparisonORM",
    "SelectionMeasurementORM",
    "ComparisonGroupMemberORM",
    "ComparisonGroupORM",
]
