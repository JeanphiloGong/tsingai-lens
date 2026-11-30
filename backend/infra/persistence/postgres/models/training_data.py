"""Persistence mappings for offline training-data processing jobs."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from infra.persistence.postgres.base import Base


class TrainingDataJobORM(Base):
    __tablename__ = "training_data_jobs"
    __table_args__ = (
        UniqueConstraint(
            "task_id",
            "output_id",
            "trigger_kind",
            "trigger_revision",
            name="uq_training_data_job_trigger",
        ),
        Index("ix_training_data_job_claim", "status", "available_at"),
    )

    job_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(128), nullable=False)
    output_id: Mapped[str] = mapped_column(String(128), nullable=False)
    trigger_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    trigger_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TrainingDataFeedbackEventORM(Base):
    __tablename__ = "training_data_feedback_events"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "output_id",
            "feedback_revision",
            name="uq_training_data_feedback_event_revision",
        ),
        CheckConstraint(
            "action IN ('upsert', 'delete')",
            name="training_data_feedback_event_action_valid",
        ),
        Index("ix_training_data_feedback_event_output", "user_id", "output_id"),
    )

    feedback_event_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    output_id: Mapped[str] = mapped_column(String(128), nullable=False)
    task_id: Mapped[str] = mapped_column(String(128), nullable=False)
    feedback_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
