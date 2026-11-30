"""Persistence mapping for Research Work Items."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from infra.persistence.postgres.base import Base


class WorkItemORM(Base):
    __tablename__ = "research_work_items"
    __table_args__ = (
        Index("ix_work_item_scope", "workspace_id", "status", "updated_at"),
        CheckConstraint(
            "kind IN ('workspace_analysis', 'objective_research')",
            name="research_work_item_kind_valid",
        ),
        CheckConstraint(
            "status IN ('active', 'waiting_for_review', 'blocked', 'completed', 'failed', 'cancelled')",
            name="research_work_item_status_valid",
        ),
        CheckConstraint("current_stage <> ''", name="research_work_item_stage_not_empty"),
        CheckConstraint("revision >= 0", name="research_work_item_revision_non_negative"),
    )

    work_item_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("workspaces.workspace_id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    current_stage: Mapped[str] = mapped_column(String(64), nullable=False)
    objective_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    parent_work_item_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("research_work_items.work_item_id"),
        nullable=True,
    )
    document_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    input_revision_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    output_revision_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    requires_user_confirmation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    blocked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ResearchWorkItemTaskORM(Base):
    __tablename__ = "research_work_item_tasks"
    __table_args__ = (
        UniqueConstraint(
            "work_item_id",
            "work_item_revision",
            name="research_work_item_task_revision_unique",
        ),
    )

    work_item_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("research_work_items.work_item_id", ondelete="CASCADE"),
        primary_key=True,
    )
    task_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("agent_tasks.task_id", ondelete="CASCADE"),
        primary_key=True,
    )
    work_item_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ResearchWorkItemRevisionORM(Base):
    __tablename__ = "research_work_item_revisions"
    __table_args__ = (
        UniqueConstraint(
            "work_item_id",
            "stage",
            "revision_kind",
            "revision_id",
            "role",
            name="research_work_item_revision_identity_unique",
        ),
        CheckConstraint(
            "role IN ('input', 'output')",
            name="research_work_item_revision_role_valid",
        ),
    )

    work_item_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("research_work_items.work_item_id", ondelete="CASCADE"),
        primary_key=True,
    )
    stage: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision_kind: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
