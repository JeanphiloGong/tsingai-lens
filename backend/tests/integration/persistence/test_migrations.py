from __future__ import annotations

import ast
import json
from datetime import datetime, timezone
from pathlib import Path

import infra.persistence.postgres.models  # noqa: F401
import pytest
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from infra.persistence.postgres.base import Base
from tests.integration.persistence.database_cleanup import reset_postgres_schema
from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    create_engine,
    inspect,
    select,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import URL

BACKEND_ROOT = Path(__file__).resolve().parents[3]
HEAD_REVISION = "20261216_0129"
IDENTITY_REVISION = "20261104_0099"
# Keep historical rollback cases before the irreversible PostgreSQL identity cutover.
PRE_IDENTITY_REVISION = "20261102_0098"
POSTGRES_IDENTIFIER_LIMIT = 63
AFTER_IDENTITY_TABLES = {
    "research_work_items",
    "research_work_item_tasks",
    "research_work_item_revisions",
    "agent_task_messages",
    "sft_export_runs",
    "training_data_candidates",
    "training_data_feedback_events",
    "training_data_jobs",
    "agent_tasks",
    "agent_operations",
    "agent_task_steps",
    "model_assignments",
    "model_connection_audit",
}
# These tables remain in PostgreSQL for historical data access after their
# runtime modules were retired from the current ORM metadata.
RETAINED_LEGACY_TABLES = {
    "evaluation_gold_sets",
    "evaluation_prediction_snapshots",
    "evaluation_runs",
    "objective_experiment_plans",
}


def _expected_pre_identity_tables() -> list[str]:
    tables = set(Base.metadata.tables) - AFTER_IDENTITY_TABLES - {"chat_conversations"}
    tables.discard("workspaces")
    tables.add("collections")
    historical_tables = {
        "finding_curation_records", "finding_feedback_records", "objective_analysis_legacy_checkpoints",
        "analysis_jobs", "chat_message_feedback", "chat_sessions", "chat_tool_calls",
        "feedback_analysis_results", "feedback_annotations", "feedback_cases",
        "feedback_dataset_exports", "feedback_dataset_migration_runs",
        "feedback_dataset_samples", "feedback_dataset_snapshots", "feedback_datasets",
        "feedback_export_members", "feedback_export_previews", "feedback_review_decisions",
        "feedback_sample_actions", "feedback_sample_revisions",
        "feedback_signal_analysis_results", "tool_failure_analysis_results",
        "evaluation_gold_sets", "evaluation_prediction_snapshots", "evaluation_runs",
        "objective_experiment_plans", "pipeline_runs",
    }
    return sorted(
        tables | historical_tables | {"chat_sessions", "auth_users", "auth_sessions", "alembic_version"}
    )


def test_model_connection_migration_creates_schema_and_protects_records(
    postgres_sync_engine,
) -> None:
    reset_postgres_schema(postgres_sync_engine)
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    with postgres_sync_engine.begin() as connection:
        config.attributes["connection"] = connection
        # The bootstrap migration imports current ORM metadata. Remove the new,
        # empty table to exercise upgrading an actual pre-registry database.
        command.upgrade(config, PRE_IDENTITY_REVISION)
        command.downgrade(config, "20261020_0088")
        assert not inspect(connection).has_table("model_connections")
        command.upgrade(config, "20261101_0092")

        inspector = inspect(connection)
        assert inspector.get_pk_constraint("model_connections")[
            "constrained_columns"
        ] == ["connection_id"]
        assert "revision" not in {
            item["name"] for item in inspector.get_columns("model_connections")
        }
        assert inspector.get_check_constraints("model_connections") == []
        indexes = {
            item["name"]: item for item in inspector.get_indexes("model_connections")
        }
        assert set(indexes) == {"ix_model_connections_enabled"}

        connections = Table("model_connections", MetaData(), autoload_with=connection)
        now = datetime.now(timezone.utc)
        connection.execute(
            connections.insert().values(
                connection_id="lab-a",
                display_name="Lab A",
                base_url="https://model.example.invalid/v1",
                model="lab-chat-a",
                created_at=now,
                updated_at=now,
            )
        )
        with pytest.raises(RuntimeError, match="history must be exported"):
            with connection.begin_nested():
                command.downgrade(config, "20261020_0088")

        row = connection.execute(select(connections)).mappings().one()
        assert row["connection_id"] == "lab-a"
        assert row["enabled"] is False
        assert row["api_key_ref"] is None
        assert row["context_window_tokens"] is None
        assert row["max_output_tokens"] is None
        assert row["request_timeout_seconds"] is None
        assert (
            MigrationContext.configure(connection).get_current_revision()
            == "20261101_0092"
        )


def test_model_connection_revision_removal_preserves_configuration(
    postgres_sync_engine,
) -> None:
    reset_postgres_schema(postgres_sync_engine)
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    with postgres_sync_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, PRE_IDENTITY_REVISION)
        command.downgrade(config, "20261031_0090")
        old_connections = Table("model_connections", MetaData(), autoload_with=connection)
        now = datetime.now(timezone.utc)
        record = {
            "connection_id": "lab-a",
            "revision": 3,
            "display_name": "Lab A",
            "base_url": "https://model.example.invalid/v1",
            "model": "lab-chat-a",
            "api_key_ref": "env:LENS_MODEL_KEY_LAB_A",
            "enabled": True,
            "context_window_tokens": 65536,
            "max_output_tokens": 8192,
            "request_timeout_seconds": 180.0,
            "created_at": now,
            "updated_at": now,
        }
        connection.execute(old_connections.insert().values(record))

        command.upgrade(config, "20261101_0092")
        connections = Table("model_connections", MetaData(), autoload_with=connection)
        expected = {key: value for key, value in record.items() if key != "revision"}
        assert dict(connection.execute(select(connections)).mappings().one()) == expected

        # Downgrade restores the old shape, not the discarded revision number.
        command.downgrade(config, "20261031_0090")
        restored = connection.execute(select(old_connections)).mappings().one()
        assert dict(restored) == {**expected, "revision": 1}
        command.upgrade(config, "20261101_0092")
        assert dict(connection.execute(select(connections)).mappings().one()) == expected


def test_model_connection_revision_removal_refuses_duplicate_ids_without_data_loss(
    postgres_sync_engine,
) -> None:
    reset_postgres_schema(postgres_sync_engine)
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    with postgres_sync_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, PRE_IDENTITY_REVISION)
        command.downgrade(config, "20261020_0088")
        command.upgrade(config, "20261031_0090")
        connections = Table("model_connections", MetaData(), autoload_with=connection)
        now = datetime.now(timezone.utc)
        connection.execute(
            connections.insert(),
            [
                {
                    "connection_id": "lab-a",
                    "revision": revision,
                    "display_name": "Lab A",
                    "base_url": "https://model.example.invalid/v1",
                    "model": f"lab-chat-{revision}",
                    "enabled": revision == 2,
                    "created_at": now,
                    "updated_at": now,
                }
                for revision in (1, 2)
            ],
        )
        before = connection.execute(
            select(connections).order_by(connections.c.revision)
        ).mappings().all()

        with pytest.raises(RuntimeError, match="Assign distinct connection IDs"):
            with connection.begin_nested():
                command.upgrade(config, "20261101_0092")

        assert connection.execute(
            select(connections).order_by(connections.c.revision)
        ).mappings().all() == before
        assert inspect(connection).get_pk_constraint("model_connections")[
            "constrained_columns"
        ] == ["connection_id", "revision"]
        assert (
            MigrationContext.configure(connection).get_current_revision()
            == "20261031_0090"
        )


def test_migration_and_orm_names_fit_postgres_identifier_limit() -> None:
    violations: list[str] = []
    migration_root = BACKEND_ROOT / "migrations" / "versions"
    for path in sorted(migration_root.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.keyword) or node.arg != "name":
                continue
            value = node.value.value if isinstance(node.value, ast.Constant) else None
            if isinstance(value, str) and len(value) > POSTGRES_IDENTIFIER_LIMIT:
                violations.append(f"{path.name}:{node.lineno}:{value}")

    preparer = postgresql.dialect().identifier_preparer
    for table in Base.metadata.tables.values():
        for constraint in table.constraints:
            if not constraint.name:
                continue
            rendered = preparer.format_constraint(constraint).strip('"')
            if len(rendered) > POSTGRES_IDENTIFIER_LIMIT:
                violations.append(f"orm:{table.name}:{rendered}")
        for index in table.indexes:
            if not index.name:
                continue
            rendered = preparer.format_index(index).strip('"')
            if len(rendered) > POSTGRES_IDENTIFIER_LIMIT:
                violations.append(f"orm:{table.name}:{rendered}")

    assert violations == []


def test_retired_chat_tables_upgrade_and_schema_downgrade(tmp_path) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'retired-chat.sqlite'}")
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    # Model-call audits are reintroduced by the P1 feedback-analysis slice;
    # only the retired correction workflow should remain absent at head.
    retired = {
        "chat_correction_cases",
        "chat_correction_samples",
        "chat_correction_reviews",
        "chat_correction_datasets",
        "chat_correction_candidates",
    }
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260923_0064")
        before = set(inspect(connection).get_table_names())
        assert retired <= before
        command.upgrade(config, "20260924_0074")
        before_irreversible = set(inspect(connection).get_table_names())
        assert retired.isdisjoint(before_irreversible)
        assert "chat_model_calls" in before_irreversible
        assert "feedback_dataset_snapshots" in before_irreversible
        command.downgrade(config, "20260923_0064")
        after_downgrade = set(inspect(connection).get_table_names())
        assert retired <= after_downgrade
        assert "chat_model_calls" in after_downgrade
        command.upgrade(config, "20260924_0074")
        command.upgrade(config, PRE_IDENTITY_REVISION)
        final = set(inspect(connection).get_table_names())
        assert retired.isdisjoint(final)
        assert "chat_model_calls" in final
        assert "feedback_dataset_snapshots" in final
        with pytest.raises(RuntimeError, match="irreversible"):
            command.downgrade(config, "20260924_0074")
    engine.dispose()


def test_ordered_chat_migration_preserves_scalar_history_and_refuses_loss(
    tmp_path,
) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'chat-history.sqlite'}")
    metadata = MetaData()
    messages = Table(
        "chat_messages",
        metadata,
        Column("message_id", String, primary_key=True),
        Column("session_id", String),
        Column("role", String),
        Column("content", String),
        Column("tool_call_id", String),
        Column("tool_name", String),
        Column("tool_arguments", JSON),
    )
    calls = Table(
        "chat_tool_calls",
        metadata,
        Column("tool_call_id", String, primary_key=True),
        Column("session_id", String),
        Column("assistant_message_id", String),
        Column("name", String),
        Column("arguments", JSON),
        UniqueConstraint(
            "assistant_message_id", name="uq_chat_tool_calls_assistant_message"
        ),
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        metadata.create_all(connection)
        command.stamp(config, "20260908_0046")
        connection.execute(
            messages.insert().values(
                message_id="m1",
                session_id="s1",
                role="assistant",
                content="",
                tool_call_id="c1",
                tool_name="read_source",
                tool_arguments={"document_id": "p1"},
            )
        )
        connection.execute(
            calls.insert().values(
                tool_call_id="c1",
                session_id="s1",
                assistant_message_id="m1",
                name="read_source",
                arguments={"document_id": "p1"},
            )
        )
        command.upgrade(config, "7f4a0a872e9d")
        target_calls = Table("chat_tool_calls", MetaData(), autoload_with=connection)
        assert connection.execute(select(target_calls.c.position)).scalar_one() == 0
        assert "tool_arguments" not in {
            c["name"] for c in inspect(connection).get_columns("chat_messages")
        }
        connection.execute(
            target_calls.insert().values(
                tool_call_id="c2",
                session_id="s1",
                assistant_message_id="m1",
                position=1,
                name="read_source",
                arguments={"document_id": "p2"},
            )
        )
        with pytest.raises(RuntimeError, match="multiple calls would be lost"):
            command.downgrade(config, "20260908_0046")
        target_calls = Table("chat_tool_calls", MetaData(), autoload_with=connection)
        assert len(connection.execute(select(target_calls)).all()) == 2
        connection.execute(
            target_calls.delete().where(target_calls.c.tool_call_id == "c2")
        )
        command.downgrade(config, "20260908_0046")
        old_message = connection.execute(select(messages)).mappings().one()
        assert old_message["tool_call_id"] == "c1"
        assert old_message["tool_arguments"] == {"document_id": "p1"}
        connection.execute(
            messages.update().values(tool_arguments={"document_id": "wrong"})
        )
        with pytest.raises(RuntimeError, match="does not match durable calls"):
            command.upgrade(config, "7f4a0a872e9d")
    engine.dispose()


def test_empty_database_upgrades_to_current_document_schema(tmp_path) -> None:
    engine = create_engine(
        URL.create(
            "sqlite+pysqlite",
            database=str(tmp_path / "migration.sqlite"),
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    assert ScriptDirectory.from_config(config).get_current_head() == HEAD_REVISION

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, PRE_IDENTITY_REVISION)

        assert MigrationContext.configure(connection).get_current_revision() == (
            PRE_IDENTITY_REVISION
        )
        expected = _expected_pre_identity_tables()
        assert inspect(connection).get_table_names() == expected
        assert "collection_builds" not in expected
        assert "document_versions" not in expected
        assert "paper_fact_builds" not in expected
        assert "comparison_builds" not in expected
        assert {
            "document_id",
            "collection_id",
            "sha256",
            "status",
        }.issubset(
            {column["name"] for column in inspect(connection).get_columns("documents")}
        )
        document_columns = {
            column["name"] for column in inspect(connection).get_columns("documents")
        }
        assert {
            "parser_version",
            "document_analysis_version",
            "source_fingerprint",
            "profile_fingerprint",
            "preparation_fingerprint",
        }.isdisjoint(document_columns)
        preparation_columns = {
            column["name"]
            for column in inspect(connection).get_columns("document_preparations")
        }
        assert {
            "source_format",
            "parser_name",
            "parser_version",
            "source_fingerprint",
            "artifact_json",
            "profile_json",
            "paper_map_payload",
        }.issubset(preparation_columns)
        assert "paper_maps" not in expected
        assert "evaluation_gold_items" not in expected
        assert "evaluation_prediction_items" not in expected
        assert "evaluation_scores" not in expected
        assert "evaluation_failures" not in expected
        assert {
            "items",
        }.issubset(
            {
                column["name"]
                for column in inspect(connection).get_columns("evaluation_gold_sets")
            }
        )
        assert {
            "items",
        }.issubset(
            {
                column["name"]
                for column in inspect(connection).get_columns(
                    "evaluation_prediction_snapshots"
                )
            }
        )
        assert {"scores", "failures"}.issubset(
            {
                column["name"]
                for column in inspect(connection).get_columns("evaluation_runs")
            }
        )
        assert "document_sources" not in expected
        assert "document_profiles" not in expected
        collection_columns = {
            column["name"] for column in inspect(connection).get_columns("collections")
        }
        assert "paper_count" not in collection_columns
        assert {"document_id", "created_at", "updated_at"}.issubset(preparation_columns)
        pipeline_run_columns = {
            column["name"]
            for column in inspect(connection).get_columns("pipeline_runs")
        }
        assert {
            "run_id",
            "pipeline_name",
            "scope_type",
            "scope_id",
            "input_fingerprint",
            "record_json",
        }.issubset(pipeline_run_columns)
        assert "tasks" not in expected
        assert "task_stages" not in expected
        assert "payload" in {
            column["name"]
            for column in inspect(connection).get_columns("objective_analyses")
        }
        assert "source_contexts" in {
            column["name"]
            for column in inspect(connection).get_columns("chat_messages")
        }
        assert {
            "plan_version",
            "parent_plan_id",
            "structured_plan",
            "updated_by",
        }.issubset(
            {
                column["name"]
                for column in inspect(connection).get_columns(
                    "objective_experiment_plans"
                )
            }
        )

        with pytest.raises(RuntimeError, match="irreversible"):
            command.downgrade(config, "20260827_0037")

    engine.dispose()


def test_existing_paper_experiment_database_adds_binding_metadata(tmp_path) -> None:
    """The V11 metadata migration upgrades old experiment tables in place."""

    engine = create_engine(
        URL.create(
            "sqlite+pysqlite",
            database=str(tmp_path / "paper-experiment-binding-metadata.sqlite"),
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260924_0066")
        # Revision 0038 historically created PaperExperiment from the ORM
        # snapshot that was current at that time.  The maintained ORM now
        # contains the V11 fields, so an empty-database replay would otherwise
        # make 0066 look already migrated.  Remove those fields here to model
        # an actual pre-0078 database before exercising the migration.
        for table_name, column_names in (
            (
                "experimental_variant",
                (
                    "identity_specificity",
                    "missing_dimensions_json",
                    "identity_evidence_json",
                ),
            ),
            (
                "test_condition",
                (
                    "protocol_specificity",
                    "test_identity_status",
                    "protocol_completeness",
                    "missing_parameters_json",
                    "method",
                    "standard",
                    "outcome_scope_json",
                    "binding_source_refs_json",
                    "protocol_evidence_json",
                ),
            ),
        ):
            for column_name in column_names:
                connection.exec_driver_sql(
                    f'ALTER TABLE "{table_name}" DROP COLUMN "{column_name}"'
                )
        variant_columns = {
            column["name"]
            for column in inspect(connection).get_columns("experimental_variant")
        }
        test_columns = {
            column["name"]
            for column in inspect(connection).get_columns("test_condition")
        }
        assert {
            "identity_specificity",
            "missing_dimensions_json",
            "identity_evidence_json",
        }.isdisjoint(variant_columns)
        assert {
            "protocol_specificity",
            "test_identity_status",
            "protocol_completeness",
            "missing_parameters_json",
            "method",
            "standard",
            "outcome_scope_json",
            "binding_source_refs_json",
            "protocol_evidence_json",
        }.isdisjoint(test_columns)

        command.upgrade(config, PRE_IDENTITY_REVISION)
        variant_columns = {
            column["name"]
            for column in inspect(connection).get_columns("experimental_variant")
        }
        test_columns = {
            column["name"]
            for column in inspect(connection).get_columns("test_condition")
        }
        assert {
            "identity_specificity",
            "missing_dimensions_json",
            "identity_evidence_json",
        }.issubset(variant_columns)
        assert {
            "protocol_specificity",
            "test_identity_status",
            "protocol_completeness",
            "missing_parameters_json",
            "method",
            "standard",
            "outcome_scope_json",
            "binding_source_refs_json",
            "protocol_evidence_json",
        }.issubset(test_columns)

        command.downgrade(config, "20260925_0077")
        variant_columns = {
            column["name"]
            for column in inspect(connection).get_columns("experimental_variant")
        }
        test_columns = {
            column["name"]
            for column in inspect(connection).get_columns("test_condition")
        }
        assert {
            "identity_specificity",
            "missing_dimensions_json",
            "identity_evidence_json",
        }.isdisjoint(variant_columns)
        assert {
            "protocol_specificity",
            "test_identity_status",
            "protocol_completeness",
            "missing_parameters_json",
            "method",
            "standard",
            "outcome_scope_json",
            "binding_source_refs_json",
            "protocol_evidence_json",
        }.isdisjoint(test_columns)

        # The logical V11 columns must be reproducible after a rollback.  This
        # matters because the historical 0038 cutover can physically create
        # them early from the current ORM metadata, while 0078 still owns the
        # migration boundary for their persisted behavior.
        command.upgrade(config, PRE_IDENTITY_REVISION)
        variant_columns = {
            column["name"]
            for column in inspect(connection).get_columns("experimental_variant")
        }
        test_columns = {
            column["name"]
            for column in inspect(connection).get_columns("test_condition")
        }
        assert {
            "identity_specificity",
            "missing_dimensions_json",
            "identity_evidence_json",
        }.issubset(variant_columns)
        assert {
            "protocol_specificity",
            "test_identity_status",
            "protocol_completeness",
            "missing_parameters_json",
            "method",
            "standard",
            "outcome_scope_json",
            "binding_source_refs_json",
            "protocol_evidence_json",
        }.issubset(test_columns)

    engine.dispose()


def test_feedback_signal_migration_replays_without_changing_p1_result_identity(
    tmp_path,
) -> None:
    """0076 adds the message-signal path while preserving the P1 table contract."""

    engine = create_engine(
        URL.create(
            "sqlite+pysqlite",
            database=str(tmp_path / "feedback-signal-migration.sqlite"),
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        # The historical 0038 cutover creates the then-current ORM metadata
        # while rebuilding an empty database.  Round-trip from the real head
        # so 0076's own downgrade removes those objects before replaying them.
        command.upgrade(config, PRE_IDENTITY_REVISION)
        initial = inspect(connection)
        old_result_columns = {
            column["name"]: column["nullable"]
            for column in initial.get_columns("feedback_analysis_results")
        }
        assert old_result_columns["feedback_id"] is False
        assert "feedback_signal_analysis_results" in initial.get_table_names()
        assert "signal_analysis_result_ids" in {
            column["name"] for column in initial.get_columns("feedback_cases")
        }
        assert "tool_failure_analysis_results" in initial.get_table_names()
        assert "tool_failure_analysis_result_ids" in {
            column["name"] for column in initial.get_columns("feedback_cases")
        }

        command.downgrade(config, "20260924_0075")
        after_downgrade = inspect(connection)
        assert MigrationContext.configure(connection).get_current_revision() == (
            "20260924_0075"
        )
        assert (
            "feedback_signal_analysis_results" not in after_downgrade.get_table_names()
        )
        assert "signal_analysis_result_ids" not in {
            column["name"] for column in after_downgrade.get_columns("feedback_cases")
        }
        assert "tool_failure_analysis_results" not in after_downgrade.get_table_names()
        assert "tool_failure_analysis_result_ids" not in {
            column["name"] for column in after_downgrade.get_columns("feedback_cases")
        }
        downgraded_result_columns = {
            column["name"]: column["nullable"]
            for column in after_downgrade.get_columns("feedback_analysis_results")
        }
        assert downgraded_result_columns == old_result_columns

        command.upgrade(config, PRE_IDENTITY_REVISION)
        assert (
            MigrationContext.configure(connection).get_current_revision()
            == PRE_IDENTITY_REVISION
        )
        replayed = inspect(connection)
        assert "feedback_signal_analysis_results" in replayed.get_table_names()
        assert "signal_analysis_result_ids" in {
            column["name"] for column in replayed.get_columns("feedback_cases")
        }
        assert "tool_failure_analysis_results" in replayed.get_table_names()
        assert "tool_failure_analysis_result_ids" in {
            column["name"] for column in replayed.get_columns("feedback_cases")
        }
        replayed_result_columns = {
            column["name"]: column["nullable"]
            for column in replayed.get_columns("feedback_analysis_results")
        }
        assert replayed_result_columns == old_result_columns

    engine.dispose()


def test_legacy_objective_checkpoints_are_classified_with_sqlite_autoincrement(
    tmp_path,
) -> None:
    engine = create_engine(
        URL.create(
            "sqlite+pysqlite",
            database=str(tmp_path / "legacy-objective-checkpoints.sqlite"),
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260924_0074")
        analyses = Table("objective_analyses", MetaData(), autoload_with=connection)
        now = datetime(2026, 9, 24, 12, tzinfo=timezone.utc)
        connection.execute(
            analyses.insert().values(
                collection_id="legacy-collection",
                objective_id="legacy-objective",
                analysis_version=1,
                status="succeeded",
                payload={
                    "document_evidence_checkpoints": {
                        "paper-1:fp-1": {
                            "document_id": "paper-1",
                            "input_fingerprint": "fp-1",
                            "status": "succeeded",
                            "contribution": {"document_id": "paper-1"},
                        }
                    },
                    "other_metadata": {"preserve": True},
                },
                created_at=now,
                updated_at=now,
            )
        )

        command.upgrade(config, PRE_IDENTITY_REVISION)

        legacy = Table(
            "objective_analysis_legacy_checkpoints",
            MetaData(),
            autoload_with=connection,
        )
        classified = connection.execute(select(legacy)).mappings().all()
        assert len(classified) == 1
        assert classified[0]["id"] == 1
        assert classified[0]["classification"] == "manual_review_required"
        assert len(classified[0]["payload_hash"]) == 64
        current = connection.execute(select(analyses)).mappings().one()
        assert "document_evidence_checkpoints" not in current["payload"]
        assert current["payload"]["other_metadata"] == {"preserve": True}
        assert current["payload"]["scientific_record_source"] == "legacy_snapshot"
        assert current["updated_at"] != now

        with pytest.raises(RuntimeError, match="irreversible"):
            command.downgrade(config, "20260924_0074")

    engine.dispose()


def test_legacy_checkpoint_migration_handles_empty_and_malformed_payloads(
    tmp_path,
) -> None:
    engine = create_engine(
        URL.create(
            "sqlite+pysqlite",
            database=str(tmp_path / "legacy-objective-payload-shapes.sqlite"),
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260924_0074")
        analyses = Table("objective_analyses", MetaData(), autoload_with=connection)
        now = datetime(2026, 9, 24, 12, tzinfo=timezone.utc)
        connection.execute(
            analyses.insert(),
            [
                {
                    "collection_id": "legacy-collection",
                    "objective_id": "empty-checkpoint",
                    "analysis_version": 1,
                    "status": "succeeded",
                    "payload": {
                        "document_evidence_checkpoints": {},
                        "origin": "system_generated",
                    },
                    "created_at": now,
                    "updated_at": now,
                },
                {
                    "collection_id": "legacy-collection",
                    "objective_id": "malformed-payload",
                    "analysis_version": 1,
                    "status": "succeeded",
                    "payload": "legacy scalar payload",
                    "created_at": now,
                    "updated_at": now,
                },
                {
                    "collection_id": "legacy-collection",
                    "objective_id": "already-experiment-backed",
                    "analysis_version": 1,
                    "status": "succeeded",
                    "payload": {
                        "origin": "system_generated",
                        "scientific_record_source": "experiment_graph",
                    },
                    "created_at": now,
                    "updated_at": now,
                },
                {
                    "collection_id": "legacy-collection",
                    "objective_id": "authored-with-legacy-marker",
                    "analysis_version": 2,
                    "status": "succeeded",
                    "payload": {
                        "origin": "human_authored",
                        "scientific_record_source": "legacy_snapshot",
                    },
                    "created_at": now,
                    "updated_at": now,
                },
            ],
        )

        command.upgrade(config, PRE_IDENTITY_REVISION)
        empty = (
            connection.execute(
                select(analyses).where(analyses.c.objective_id == "empty-checkpoint")
            )
            .mappings()
            .one()
        )
        malformed = (
            connection.execute(
                select(analyses).where(analyses.c.objective_id == "malformed-payload")
            )
            .mappings()
            .one()
        )
        already_experiment_backed = (
            connection.execute(
                select(analyses).where(
                    analyses.c.objective_id == "already-experiment-backed"
                )
            )
            .mappings()
            .one()
        )
        authored = (
            connection.execute(
                select(analyses).where(
                    analyses.c.objective_id == "authored-with-legacy-marker"
                )
            )
            .mappings()
            .one()
        )

        assert empty["payload"] == {
            "origin": "system_generated",
            "scientific_record_source": "legacy_snapshot",
        }
        assert malformed["payload"] == {
            "legacy_payload": "legacy scalar payload",
            "scientific_record_source": "legacy_snapshot",
        }
        assert already_experiment_backed["payload"] == {
            "origin": "system_generated",
            "scientific_record_source": "experiment_graph",
        }
        assert authored["payload"] == {
            "origin": "human_authored",
            "scientific_record_source": "authored_snapshot",
        }

    engine.dispose()


def test_redundant_source_and_collection_fields_are_removed_without_data_loss(
    tmp_path,
) -> None:
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(tmp_path / "compact-source.sqlite"))
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    now = datetime(2026, 9, 8, 9, tzinfo=timezone.utc)

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260908_0051")
        metadata = MetaData()
        auth_users = Table("auth_users", metadata, autoload_with=connection)
        collections = Table("collections", metadata, autoload_with=connection)
        documents = Table("documents", metadata, autoload_with=connection)
        sources = Table("document_sources", metadata, autoload_with=connection)
        connection.exec_driver_sql(
            "ALTER TABLE collections ADD COLUMN paper_count INTEGER NOT NULL DEFAULT 0"
        )
        connection.exec_driver_sql(
            "ALTER TABLE document_sources ADD COLUMN source_id VARCHAR(128)"
        )
        connection.exec_driver_sql(
            "ALTER TABLE document_sources ADD COLUMN collection_id VARCHAR(64)"
        )
        connection.exec_driver_sql(
            "ALTER TABLE document_sources ADD COLUMN tree_json JSON"
        )
        metadata.clear()
        auth_users = Table("auth_users", metadata, autoload_with=connection)
        collections = Table("collections", metadata, autoload_with=connection)
        documents = Table("documents", metadata, autoload_with=connection)
        sources = Table("document_sources", metadata, autoload_with=connection)
        connection.execute(
            auth_users.insert().values(
                user_id="compact-user",
                email="compact@example.com",
                display_name=None,
                password_hash="synthetic-password-hash",
                created_at=now,
            )
        )
        connection.execute(
            collections.insert().values(
                collection_id="compact-collection",
                owner_user_id="compact-user",
                name="Compact collection",
                description=None,
                status="uploaded",
                created_at=now,
                updated_at=now,
            )
        )
        connection.execute(
            documents.insert().values(
                document_id="compact-document",
                collection_id="compact-collection",
                original_filename="paper.pdf",
                stored_filename="paper.pdf",
                storage_key="compact-collection/paper.pdf",
                sha256="a" * 64,
                media_type="application/pdf",
                status="ready",
                size_bytes=10,
                document_order=0,
                created_at=now,
                updated_at=now,
            )
        )
        artifact = {"document": {"document_id": "compact-document"}, "blocks": []}
        connection.execute(
            sources.insert().values(
                source_id="src_compact-document",
                document_id="compact-document",
                collection_id="compact-collection",
                source_format="pdf",
                parser_name="legacy-parser",
                parser_version="legacy.v1",
                source_fingerprint="b" * 64,
                artifact_json=artifact,
                tree_json={"nodes": {"root": {}}},
                created_at=now,
                updated_at=now,
            )
        )

        command.upgrade(config, PRE_IDENTITY_REVISION)
        preparations = Table(
            "document_preparations", MetaData(), autoload_with=connection
        )
        source = connection.execute(select(preparations)).mappings().one()
        assert source["document_id"] == "compact-document"
        assert source["artifact_json"] == artifact
        assert "profile_json" in preparations.c
        assert "paper_map_payload" in preparations.c
        assert "document_sources" not in inspect(connection).get_table_names()
        assert "paper_count" not in {
            column["name"] for column in inspect(connection).get_columns("collections")
        }
    engine.dispose()


def test_evaluation_children_are_embedded_before_tables_are_removed(tmp_path) -> None:
    engine = create_engine(
        URL.create(
            "sqlite+pysqlite", database=str(tmp_path / "evaluation-merge.sqlite")
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260908_0050")
        metadata = MetaData()
        gold_sets = Table("evaluation_gold_sets", metadata, autoload_with=connection)
        gold_items = Table(
            "evaluation_gold_items",
            metadata,
            Column("gold_item_id", String, primary_key=True),
            Column("gold_id", String, nullable=False),
            Column("document_id", String, nullable=False),
            Column("family", String, nullable=False),
            Column("item_key", String, nullable=False),
            Column("payload", JSON, nullable=False),
            Column("evidence_refs", JSON, nullable=False),
            Column("metadata_json", JSON, nullable=False),
        )
        snapshots = Table(
            "evaluation_prediction_snapshots", metadata, autoload_with=connection
        )
        prediction_items = Table(
            "evaluation_prediction_items",
            metadata,
            Column("snapshot_id", String, primary_key=True),
            Column("item_id", String, primary_key=True),
            Column("document_id", String, nullable=False),
            Column("family", String, nullable=False),
            Column("item_key", String, nullable=False),
            Column("payload", JSON, nullable=False),
            Column("source_refs", JSON, nullable=False),
            Column("confidence", Integer, nullable=True),
        )
        runs = Table("evaluation_runs", metadata, autoload_with=connection)
        scores = Table(
            "evaluation_scores",
            metadata,
            Column("score_id", String, primary_key=True),
            Column("evaluation_run_id", String, nullable=False),
            Column("document_id", String, nullable=True),
            Column("family", String, nullable=False),
            Column("metric", String, nullable=False),
            Column("value", Integer, nullable=False),
            Column("numerator", Integer, nullable=True),
            Column("denominator", Integer, nullable=True),
        )
        failures = Table(
            "evaluation_failures",
            metadata,
            Column("failure_id", String, primary_key=True),
            Column("evaluation_run_id", String, nullable=False),
            Column("document_id", String, nullable=False),
            Column("family", String, nullable=False),
            Column("failure_type", String, nullable=False),
            Column("likely_layer", String, nullable=False),
            Column("severity", String, nullable=False),
            Column("gold_item_id", String, nullable=True),
            Column("prediction_item_id", String, nullable=True),
            Column("gold", JSON, nullable=True),
            Column("prediction", JSON, nullable=True),
            Column("reason", String, nullable=True),
            Column("source_refs", JSON, nullable=False),
        )
        gold_items.create(connection)
        prediction_items.create(connection)
        scores.create(connection)
        failures.create(connection)

        connection.execute(
            gold_sets.insert().values(
                gold_id="gold-migrate",
                collection_id="collection-migrate",
                version="v1",
                target_layer="core",
                metric_profile="profile",
                metadata_json={},
                updated_at=datetime(2026, 9, 8, tzinfo=timezone.utc),
            )
        )
        connection.execute(
            gold_items.insert().values(
                gold_item_id="gold-item-migrate",
                gold_id="gold-migrate",
                document_id="doc-1",
                family="facts",
                item_key="doc-1:key",
                payload={"value": 1},
                evidence_refs=[],
                metadata_json={},
            )
        )
        connection.execute(
            snapshots.insert().values(
                snapshot_id="snapshot-migrate",
                collection_id="collection-migrate",
                target_layer="core",
                fact_source="source",
                system_context={},
                artifact_counts={},
                created_at=datetime(2026, 9, 8, tzinfo=timezone.utc),
            )
        )
        connection.execute(
            prediction_items.insert().values(
                snapshot_id="snapshot-migrate",
                item_id="prediction-migrate",
                document_id="doc-1",
                family="facts",
                item_key="doc-1:key",
                payload={"value": 2},
                source_refs=[],
                confidence=0.5,
            )
        )
        connection.execute(
            runs.insert().values(
                evaluation_run_id="run-migrate",
                collection_id="collection-migrate",
                gold_id="gold-migrate",
                prediction_snapshot_id="snapshot-migrate",
                target_layer="core",
                fact_source="source",
                metric_profile="profile",
                status="ready",
                summary={},
                created_at=datetime(2026, 9, 8, tzinfo=timezone.utc),
            )
        )
        connection.execute(
            scores.insert().values(
                score_id="score-migrate",
                evaluation_run_id="run-migrate",
                family="facts",
                metric="accuracy",
                value=0.5,
            )
        )
        connection.execute(
            failures.insert().values(
                failure_id="failure-migrate",
                evaluation_run_id="run-migrate",
                document_id="doc-1",
                family="facts",
                failure_type="numeric_value_mismatch",
                likely_layer="core_extraction",
                severity="medium",
                source_refs=[],
            )
        )

        command.upgrade(config, PRE_IDENTITY_REVISION)
        merged_gold = Table(
            "evaluation_gold_sets", MetaData(), autoload_with=connection
        )
        merged_snapshot = Table(
            "evaluation_prediction_snapshots", MetaData(), autoload_with=connection
        )
        merged_run = Table("evaluation_runs", MetaData(), autoload_with=connection)
        assert (
            connection.execute(
                select(merged_gold.c["items"]).where(
                    merged_gold.c.gold_id == "gold-migrate"
                )
            ).scalar_one()[0]["gold_item_id"]
            == "gold-item-migrate"
        )
        assert (
            connection.execute(
                select(merged_snapshot.c["items"]).where(
                    merged_snapshot.c.snapshot_id == "snapshot-migrate"
                )
            ).scalar_one()[0]["item_id"]
            == "prediction-migrate"
        )
        run_row = (
            connection.execute(
                select(merged_run).where(
                    merged_run.c.evaluation_run_id == "run-migrate"
                )
            )
            .mappings()
            .one()
        )
        assert run_row["scores"][0]["score_id"] == "score-migrate"
        assert run_row["failures"][0]["failure_id"] == "failure-migrate"
        assert not {
            "evaluation_gold_items",
            "evaluation_prediction_items",
            "evaluation_scores",
            "evaluation_failures",
        }.intersection(inspect(connection).get_table_names())
    engine.dispose()


def test_existing_profile_and_paper_map_rows_are_simplified(tmp_path) -> None:
    engine = create_engine(
        URL.create(
            "sqlite+pysqlite",
            database=str(tmp_path / "migration-profile-map.sqlite"),
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    now = datetime(2026, 9, 8, 9, tzinfo=timezone.utc)

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260908_0045")
        connection.exec_driver_sql(
            "ALTER TABLE document_profiles ADD COLUMN collection_id VARCHAR(64)"
        )
        connection.exec_driver_sql(
            "ALTER TABLE document_profiles ADD COLUMN source_filename TEXT"
        )
        connection.exec_driver_sql(
            "ALTER TABLE document_profiles RENAME COLUMN profile_warnings "
            "TO parsing_warnings"
        )
        connection.exec_driver_sql(
            "CREATE TABLE paper_maps ("
            "document_id VARCHAR(128) PRIMARY KEY, "
            "collection_id VARCHAR(64) NOT NULL, "
            "payload JSON NOT NULL)"
        )

        metadata = MetaData()
        auth_users = Table("auth_users", metadata, autoload_with=connection)
        collections = Table("collections", metadata, autoload_with=connection)
        documents = Table("documents", metadata, autoload_with=connection)
        profiles = Table("document_profiles", metadata, autoload_with=connection)
        paper_maps = Table("paper_maps", metadata, autoload_with=connection)
        connection.execute(
            auth_users.insert().values(
                user_id="profile-map-user",
                email="profile-map@example.com",
                display_name=None,
                password_hash="synthetic-password-hash",
                created_at=now,
            )
        )
        connection.execute(
            collections.insert().values(
                collection_id="profile-map-collection",
                owner_user_id="profile-map-user",
                name="Profile map migration",
                description=None,
                status="idle",
                created_at=now,
                updated_at=now,
            )
        )
        connection.execute(
            documents.insert().values(
                document_id="profile-map-document",
                collection_id="profile-map-collection",
                original_filename="paper.pdf",
                stored_filename="stored-paper.pdf",
                storage_key="profile-map-collection/inputs/paper.pdf",
                sha256="a" * 64,
                media_type="application/pdf",
                status="ready",
                size_bytes=42,
                document_order=0,
                created_at=now,
                updated_at=now,
            )
        )
        connection.execute(
            profiles.insert().values(
                document_id="profile-map-document",
                collection_id="profile-map-collection",
                title="Profile Map Paper",
                source_filename="paper.pdf",
                doc_type="experimental",
                parsing_warnings=["classification_uncertain"],
                confidence=0.75,
                source_fingerprint="b" * 64,
                profile_version="profile.v1",
                profile_fingerprint="c" * 64,
                generated_at=now,
            )
        )
        connection.execute(
            paper_maps.insert().values(
                document_id="profile-map-document",
                collection_id="profile-map-collection",
                payload={
                    "document_id": "profile-map-document",
                    "doc_role": "experimental",
                    "studies": [],
                    "input_fingerprint": "d" * 64,
                },
            )
        )

        command.upgrade(config, PRE_IDENTITY_REVISION)

        upgraded_preparations = Table(
            "document_preparations", MetaData(), autoload_with=connection
        )
        preparation = connection.execute(select(upgraded_preparations)).mappings().one()
        assert preparation["profile_json"]["profile_warnings"] == [
            "classification_uncertain"
        ]
        assert {"collection_id", "source_filename", "parsing_warnings"}.isdisjoint(
            upgraded_preparations.c.keys()
        )
        assert preparation["paper_map_payload"] == {
            "document_id": "profile-map-document",
            "doc_role": "experimental",
            "studies": [],
            "input_fingerprint": "d" * 64,
        }

    engine.dispose()


def test_existing_0040_database_replaces_retired_task_tables(tmp_path) -> None:
    engine = create_engine(
        URL.create(
            "sqlite+pysqlite",
            database=str(tmp_path / "migration-from-0040.sqlite"),
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260831_0040")
        command.upgrade(config, PRE_IDENTITY_REVISION)

        assert MigrationContext.configure(connection).get_current_revision() == (
            PRE_IDENTITY_REVISION
        )
        assert "pipeline_runs" in inspect(connection).get_table_names()
        assert "tasks" not in inspect(connection).get_table_names()
        assert "task_stages" not in inspect(connection).get_table_names()

    engine.dispose()


def test_existing_0044_task_history_is_backfilled_as_one_pipeline_run(tmp_path) -> None:
    engine = create_engine(
        URL.create(
            "sqlite+pysqlite",
            database=str(tmp_path / "migration-task-history.sqlite"),
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    now = datetime(2026, 9, 8, 8, 0, tzinfo=timezone.utc)
    finished = datetime(2026, 9, 8, 8, 1, tzinfo=timezone.utc)

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260908_0044")
        _create_legacy_task_tables(connection)
        metadata = MetaData()
        auth_users = Table("auth_users", metadata, autoload_with=connection)
        collections = Table("collections", metadata, autoload_with=connection)
        documents = Table("documents", metadata, autoload_with=connection)
        tasks = Table("tasks", metadata, autoload_with=connection)
        task_stages = Table("task_stages", metadata, autoload_with=connection)
        connection.execute(
            auth_users.insert().values(
                user_id="migration-user",
                email="migration@example.com",
                display_name=None,
                password_hash="synthetic-password-hash",
                created_at=now,
            )
        )
        connection.execute(
            collections.insert().values(
                collection_id="migration-collection",
                owner_user_id="migration-user",
                name="Migration collection",
                description=None,
                status="processing",
                created_at=now,
                updated_at=finished,
            )
        )
        connection.execute(
            documents.insert().values(
                document_id="migration-document",
                collection_id="migration-collection",
                original_filename="paper.pdf",
                stored_filename="paper.pdf",
                storage_key="migration-collection/inputs/paper.pdf",
                sha256="a" * 64,
                media_type="application/pdf",
                status="processing",
                size_bytes=100,
                document_order=0,
                created_at=now,
                updated_at=finished,
            )
        )
        connection.execute(
            tasks.insert().values(
                task_id="task-migration",
                collection_id="migration-collection",
                task_type="document_preparation",
                document_id="migration-document",
                mode="standard",
                input_fingerprint="b" * 64,
                status="failed",
                current_stage="document_profile",
                progress_percent=45,
                progress_detail={"phase": "document_profile"},
                errors=["profile extraction failed"],
                warnings=["parser warning"],
                details={"requested_by": "upload"},
                created_at=now,
                updated_at=finished,
                started_at=now,
                finished_at=finished,
            )
        )
        connection.execute(
            task_stages.insert().values(
                stage_id="stage-migration",
                task_id="task-migration",
                stage_kind="document_profile",
                stage_order=1,
                status="failed",
                started_at=now,
                finished_at=finished,
                errors=["profile extraction failed"],
                warnings=[],
                dependencies=[],
                stats={"duration_ms": 60000},
                output_summary={"profile_count": 0},
            )
        )

        command.upgrade(config, PRE_IDENTITY_REVISION)

        pipeline_runs = Table("pipeline_runs", MetaData(), autoload_with=connection)
        row = (
            connection.execute(
                select(pipeline_runs).where(pipeline_runs.c.run_id == "task-migration")
            )
            .mappings()
            .one()
        )
        assert row["pipeline_name"] == "document_preparation"
        assert row["scope_type"] == "document"
        assert row["scope_id"] == "migration-document"
        assert row["record_json"]["context"] == {"requested_by": "upload"}
        assert row["record_json"]["nodes"]["document_profile"] == {
            "name": "document_profile",
            "dependencies": [],
            "status": "failed",
            "errors": ["profile extraction failed"],
            "warnings": [],
            "stats": {"duration_ms": 60000},
            "timestamps": {
                "started_at": now.isoformat(),
                "finished_at": finished.isoformat(),
            },
            "output_summary": {"profile_count": 0},
        }
        assert "tasks" not in inspect(connection).get_table_names()
        assert "task_stages" not in inspect(connection).get_table_names()

    engine.dispose()


def _create_legacy_task_tables(connection) -> None:
    if "tasks" in inspect(connection).get_table_names():
        return
    metadata = MetaData()
    tasks = Table(
        "tasks",
        metadata,
        Column("task_id", String(64), primary_key=True),
        Column("collection_id", String(64), nullable=False),
        Column("task_type", String(64), nullable=False),
        Column("document_id", String(64)),
        Column("mode", String(64), nullable=False),
        Column("input_fingerprint", String(64)),
        Column("status", String(32), nullable=False),
        Column("current_stage", String(128), nullable=False),
        Column("progress_percent", Integer, nullable=False),
        Column("progress_detail", JSON),
        Column("errors", JSON, nullable=False),
        Column("warnings", JSON, nullable=False),
        Column("details", JSON, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("updated_at", DateTime(timezone=True), nullable=False),
        Column("started_at", DateTime(timezone=True)),
        Column("finished_at", DateTime(timezone=True)),
    )
    Table(
        "task_stages",
        metadata,
        Column("stage_id", String(64), primary_key=True),
        Column("task_id", String(64), nullable=False),
        Column("stage_kind", String(128), nullable=False),
        Column("stage_order", Integer, nullable=False),
        Column("status", String(32), nullable=False),
        Column("started_at", DateTime(timezone=True)),
        Column("finished_at", DateTime(timezone=True)),
        Column("errors", JSON, nullable=False),
        Column("warnings", JSON, nullable=False),
        Column("dependencies", JSON, nullable=False),
        Column("stats", JSON, nullable=False),
        Column("output_summary", JSON, nullable=False),
    )
    metadata.create_all(connection, tables=[tasks, metadata.tables["task_stages"]])


def test_existing_0041_plan_becomes_an_unstructured_first_revision(tmp_path) -> None:
    engine = create_engine(
        URL.create(
            "sqlite+pysqlite",
            database=str(tmp_path / "migration-plan-from-0041.sqlite"),
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    now = datetime(2026, 9, 7, tzinfo=timezone.utc)

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260901_0041")
        assert MigrationContext.configure(connection).get_current_revision() == (
            "20260901_0041"
        )
        metadata = MetaData()
        auth_users = Table("auth_users", metadata, autoload_with=connection)
        collections = Table("collections", metadata, autoload_with=connection)
        objectives = Table("research_objectives", metadata, autoload_with=connection)
        plans = Table("objective_experiment_plans", metadata, autoload_with=connection)
        connection.execute(
            auth_users.insert().values(
                user_id="legacy-user",
                email="legacy@example.com",
                display_name=None,
                password_hash="synthetic-password-hash",
                created_at=now,
            )
        )
        connection.execute(
            collections.insert().values(
                collection_id="legacy-collection",
                owner_user_id="legacy-user",
                name="Legacy collection",
                description=None,
                status="idle",
                created_at=now,
                updated_at=now,
            )
        )
        connection.execute(
            objectives.insert().values(
                collection_id="legacy-collection",
                objective_id="legacy-objective",
                rank=1,
                origin="system_discovered",
                created_by_tool_call_id=None,
                payload={"question": "Legacy question"},
                created_at=now,
                updated_at=now,
            )
        )
        connection.execute(
            plans.insert().values(
                plan_id="legacy-plan",
                collection_id="legacy-collection",
                objective_id="legacy-objective",
                title="Legacy plan",
                content="Previously approved prose.",
                status="draft",
                source_message_id=None,
                source_links=[],
                metadata_json={"source": "manual"},
                created_by="legacy-user",
                created_at=now,
                updated_at=now,
            )
        )

        command.upgrade(config, PRE_IDENTITY_REVISION)

        upgraded_plans = Table(
            "objective_experiment_plans", MetaData(), autoload_with=connection
        )
        row = (
            connection.execute(
                select(upgraded_plans).where(upgraded_plans.c.plan_id == "legacy-plan")
            )
            .mappings()
            .one()
        )
        assert row["plan_version"] == 1
        assert row["parent_plan_id"] is None
        assert row["structured_plan"] is None
        assert row["updated_by"] is None

    engine.dispose()


def test_existing_0039_database_adds_chat_source_context(tmp_path) -> None:
    engine = create_engine(
        URL.create(
            "sqlite+pysqlite",
            database=str(tmp_path / "migration-from-0039.sqlite"),
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260827_0039")
        connection.exec_driver_sql(
            "ALTER TABLE chat_messages DROP COLUMN source_contexts"
        )
        assert "source_contexts" not in {
            column["name"]
            for column in inspect(connection).get_columns("chat_messages")
        }

        command.upgrade(config, PRE_IDENTITY_REVISION)

        assert MigrationContext.configure(connection).get_current_revision() == (
            PRE_IDENTITY_REVISION
        )
        assert "source_contexts" in {
            column["name"]
            for column in inspect(connection).get_columns("chat_messages")
        }

    engine.dispose()


def test_v01211_database_upgrades_to_current_document_schema(tmp_path) -> None:
    engine = create_engine(
        URL.create(
            "sqlite+pysqlite",
            database=str(tmp_path / "migration-from-v01211.sqlite"),
        )
    )
    config = Config(str(BACKEND_ROOT / "alembic.ini"))

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "20260825_0036")
        assert MigrationContext.configure(connection).get_current_revision() == (
            "20260825_0036"
        )

        command.upgrade(config, PRE_IDENTITY_REVISION)

        assert MigrationContext.configure(connection).get_current_revision() == (
            PRE_IDENTITY_REVISION
        )
        assert sorted(inspect(connection).get_table_names()) == _expected_pre_identity_tables()

    engine.dispose()


def test_postgres_migration_head_matches_current_metadata(postgres_sync_engine) -> None:
    expected = sorted({*Base.metadata.tables, *RETAINED_LEGACY_TABLES, "alembic_version"})
    assert sorted(inspect(postgres_sync_engine).get_table_names()) == expected

    # Alembic's generic drift check would report the intentionally retained
    # legacy tables as removals even though they remain part of the storage
    # contract for historical data access.
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    with postgres_sync_engine.begin() as connection:
        config.attributes["connection"] = connection


def test_external_identity_cutover_preserves_collection_owner_and_requires_restore(
    postgres_sync_engine,
) -> None:
    reset_postgres_schema(postgres_sync_engine)
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    with postgres_sync_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, PRE_IDENTITY_REVISION)
        users = Table("auth_users", MetaData(), autoload_with=connection)
        collections = Table("collections", MetaData(), autoload_with=connection)
        now = datetime.now(timezone.utc)
        connection.execute(users.insert().values(
            user_id="cutover-owner", email="cutover@example.test",
            display_name="Researcher", password_hash="synthetic-hash", created_at=now,
        ))
        connection.execute(collections.insert().values(
            collection_id="cutover-collection", owner_user_id="cutover-owner",
            name="Existing research", status="idle", created_at=now, updated_at=now,
        ))
        before = dict(connection.execute(select(collections)).mappings().one())

        command.upgrade(config, IDENTITY_REVISION)

        inspector = inspect(connection)
        assert "auth_users" not in inspector.get_table_names()
        assert "auth_sessions" not in inspector.get_table_names()
        assert dict(connection.execute(select(collections)).mappings().one()) == before
        assert all(
            foreign_key["referred_table"] != "auth_users"
            for table in inspector.get_table_names()
            for foreign_key in inspector.get_foreign_keys(table)
        )
        assert MigrationContext.configure(connection).get_current_revision() == IDENTITY_REVISION
        with pytest.raises(RuntimeError, match="restore the pre-cutover database backup"):
            command.downgrade(config, PRE_IDENTITY_REVISION)


@pytest.mark.parametrize("postgres_sync_engine", ["20261212_0124"], indirect=True)
def test_task_policy_migration_preserves_pending_tasks(postgres_sync_engine) -> None:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    with postgres_sync_engine.begin() as db:
        config.attributes["connection"] = db
        db.exec_driver_sql("""
            INSERT INTO workspaces
                (workspace_id, owner_user_id, name, status, created_at, updated_at,
                 agent_permission_mode, agent_permission_revision)
            VALUES ('papers', 'owner', 'Papers', 'idle', now(), now(), 'confirm', 4),
                   ('lab', 'owner', 'Lab', 'idle', now(), now(), 'read_only', 2);
            INSERT INTO chat_conversations
                (conversation_id, workspace_id, user_id, created_at, updated_at)
            VALUES ('thread', 'papers', 'owner', now(), now());
            INSERT INTO research_work_items
                (work_item_id, workspace_id, kind, title, status, current_stage, document_ids)
            VALUES ('item', 'lab', 'objective_research', 'Annealing', 'active', 'defining_scope', '[]');
            INSERT INTO agent_tasks
                (task_id, session_id, work_item_id, work_item_revision, trigger_kind,
                 status, checkpoint_revision, started_at, updated_at)
            VALUES ('chat-task', 'thread', NULL, NULL, 'system', 'approval_required', 5, now(), now()),
                   ('research-task', NULL, 'item', 0, 'research_stage', 'accepted', 0, now(), now())
        """)
        command.upgrade(config, "20261213_0125")
        assert db.exec_driver_sql("""
            SELECT task_id, permission_mode, permission_revision, status, checkpoint_revision
            FROM agent_tasks ORDER BY task_id
        """).all() == [
            ("chat-task", "confirm", 4, "approval_required", 5),
            ("research-task", "read_only", 2, "accepted", 0),
        ]

        command.downgrade(config, "20261212_0124")
        columns = {c["name"] for c in inspect(db).get_columns("agent_tasks")}
        assert {"permission_mode", "permission_revision"}.isdisjoint(columns)
        assert db.exec_driver_sql("SELECT count(*) FROM agent_tasks").scalar_one() == 2
        command.upgrade(config, "20261213_0125")


@pytest.mark.parametrize("postgres_sync_engine", ["20261213_0125"], indirect=True)
def test_operation_risk_retirement_preserves_checkpoint_payload(
    postgres_sync_engine,
) -> None:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    checkpoint = {
        "operations": [
            {
                "operation_id": "operation-one",
                "status": "succeeded",
                "risk": "read",
                "result": {
                    "status": "succeeded",
                    "resource_refs": [{"resource_id": "document-1:results"}],
                },
            },
            {
                "operation_id": "operation-two",
                "status": "approval_required",
                "risk": "write",
                "arguments": {"value": "pending"},
            },
        ],
        "steps": [{"step_id": "step-one", "operation": "operation-one"}],
    }
    with postgres_sync_engine.begin() as db:
        config.attributes["connection"] = db
        db.exec_driver_sql("""
            INSERT INTO workspaces
                (workspace_id, owner_user_id, name, status, created_at, updated_at)
            VALUES ('risk-retirement-workspace', 'owner', 'Risk retirement', 'idle', now(), now())
        """)
        db.exec_driver_sql("""
            INSERT INTO chat_conversations
                (conversation_id, workspace_id, user_id, created_at, updated_at)
            VALUES ('risk-retirement-conversation', 'risk-retirement-workspace', 'owner', now(), now())
        """)
        db.exec_driver_sql(
            """
            INSERT INTO agent_tasks
                (task_id, session_id, trigger_kind, status, permission_mode,
                 permission_revision, checkpoint_revision, checkpoint, started_at, updated_at)
            VALUES ('risk-retirement-task', 'risk-retirement-conversation', 'system',
                    'running', 'auto', 1, 2, CAST(%(checkpoint)s AS jsonb), now(), now())
            """,
            {"checkpoint": json.dumps(checkpoint)},
        )
        db.exec_driver_sql("""
            INSERT INTO agent_operations
                (operation_id, task_id, name, arguments, arguments_digest, risk,
                 status, created_at, updated_at)
            VALUES ('operation-one', 'risk-retirement-task', 'read_source', '{}',
                    repeat('a', 64), 'read', 'succeeded', now(), now())
        """)
        command.upgrade(config, "20261215_0128")

        columns = {column["name"] for column in inspect(db).get_columns("agent_operations")}
        assert "risk" not in columns
        assert db.exec_driver_sql(
            "SELECT checkpoint FROM agent_tasks WHERE task_id = 'risk-retirement-task'"
        ).scalar_one() == {
            "operations": [
                {
                    "operation_id": "operation-one",
                    "status": "succeeded",
                    "result": {
                        "status": "succeeded",
                        "resource_refs": [{"resource_id": "document-1:results"}],
                    },
                },
                {
                    "operation_id": "operation-two",
                    "status": "approval_required",
                    "arguments": {"value": "pending"},
                },
            ],
            "steps": [{"step_id": "step-one", "operation": "operation-one"}],
        }
        with pytest.raises(RuntimeError, match="restore the pre-migration database backup"):
            command.downgrade(config, "20261213_0125")


@pytest.mark.parametrize("postgres_sync_engine", ["20261214_0127"], indirect=True)
def test_operation_permission_evidence_migration_preserves_existing_operations(
    postgres_sync_engine,
) -> None:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    with postgres_sync_engine.begin() as db:
        config.attributes["connection"] = db
        db.exec_driver_sql("""
            INSERT INTO workspaces
                (workspace_id, owner_user_id, name, status, created_at, updated_at)
            VALUES ('permission-evidence-workspace', 'owner', 'Permission evidence', 'idle', now(), now())
        """)
        db.exec_driver_sql("""
            INSERT INTO chat_conversations
                (conversation_id, workspace_id, user_id, created_at, updated_at)
            VALUES ('permission-evidence-conversation', 'permission-evidence-workspace', 'owner', now(), now())
        """)
        db.exec_driver_sql("""
            INSERT INTO agent_tasks
                (task_id, session_id, trigger_kind, status, permission_mode,
                 permission_revision, checkpoint_revision, checkpoint, started_at, updated_at)
            VALUES ('permission-evidence-task', 'permission-evidence-conversation', 'system',
                    'running', 'confirm', 6, 0, '{}', now(), now())
        """)
        db.exec_driver_sql("""
            INSERT INTO agent_operations
                (operation_id, task_id, name, arguments, arguments_digest,
                 status, created_at, updated_at)
            VALUES ('permission-evidence-operation', 'permission-evidence-task', 'write_result', '{}',
                    repeat('a', 64), 'approval_required', now(), now())
        """)

        command.upgrade(config, "20261215_0128")
        columns = {column["name"] for column in inspect(db).get_columns("agent_operations")}
        assert {"effective_permission_mode", "authorization_revision"}.issubset(columns)
        assert db.exec_driver_sql(
            """
            SELECT effective_permission_mode, authorization_revision
            FROM agent_operations
            WHERE operation_id = 'permission-evidence-operation'
            """
        ).one() == (None, None)

        command.downgrade(config, "20261214_0127")
        columns = {column["name"] for column in inspect(db).get_columns("agent_operations")}
        assert {"effective_permission_mode", "authorization_revision"}.isdisjoint(columns)


@pytest.mark.parametrize("postgres_sync_engine", ["20261215_0128"], indirect=True)
def test_permission_policy_backfill_preserves_pending_operation_decisions(
    postgres_sync_engine,
) -> None:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    with postgres_sync_engine.begin() as db:
        config.attributes["connection"] = db
        db.exec_driver_sql("""
            INSERT INTO workspaces
                (workspace_id, owner_user_id, name, status, created_at, updated_at,
                 agent_permission_mode, agent_permission_revision)
            VALUES ('backfill-workspace', 'owner', 'Backfill', 'idle', now(), now(), 'confirm', 7)
        """)
        db.exec_driver_sql("""
            INSERT INTO chat_conversations
                (conversation_id, workspace_id, user_id, created_at, updated_at)
            VALUES ('backfill-conversation', 'backfill-workspace', 'owner', now(), now())
        """)
        db.exec_driver_sql("""
            INSERT INTO agent_tasks
                (task_id, session_id, trigger_kind, status, permission_mode,
                 permission_revision, checkpoint_revision, checkpoint, started_at, updated_at)
            VALUES ('backfill-task', 'backfill-conversation', 'system',
                    'approval_required', 'confirm', 7, 3, '{}', now(), now())
        """)
        db.exec_driver_sql("""
            INSERT INTO agent_operations
                (operation_id, task_id, name, arguments, arguments_digest,
                 effective_permission_mode, authorization_revision, status,
                 decision_arguments_digest, created_at, updated_at)
            VALUES ('backfill-operation', 'backfill-task', 'write_result', '{"value":"pending"}',
                    repeat('a', 64), NULL, NULL, 'approval_required', NULL, now(), now()),
                   ('backfill-existing-operation', 'backfill-task', 'read_source', '{}',
                    repeat('b', 64), 'auto', 2, 'succeeded', NULL, now(), now()),
                   ('backfill-partial-operation', 'backfill-task', 'write_result', '{}',
                    repeat('c', 64), 'read_only', NULL, 'rejected', repeat('c', 64), now(), now())
        """)

        command.upgrade(config, HEAD_REVISION)

        assert db.exec_driver_sql(
            """
            SELECT effective_permission_mode, authorization_revision, status,
                   arguments_digest, decision_arguments_digest
            FROM agent_operations
            WHERE operation_id IN (
                'backfill-operation',
                'backfill-existing-operation',
                'backfill-partial-operation'
            )
            ORDER BY operation_id
            """
        ).all() == [
            ("auto", 2, "succeeded", "b" * 64, None),
            ("confirm", 7, "approval_required", "a" * 64, None),
            ("read_only", 7, "rejected", "c" * 64, "c" * 64),
        ]
        assert db.exec_driver_sql(
            "SELECT status, permission_mode, permission_revision FROM agent_tasks "
            "WHERE task_id = 'backfill-task'"
        ).one() == ("approval_required", "confirm", 7)

        with pytest.raises(RuntimeError, match="Restore the pre-backfill PostgreSQL backup"):
            with db.begin_nested():
                command.downgrade(config, "20261215_0128")
