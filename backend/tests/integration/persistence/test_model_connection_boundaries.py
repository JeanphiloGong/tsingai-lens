from __future__ import annotations

from infra.llm.model_credentials import encrypt_api_key

from datetime import datetime, timezone

import pytest
from sqlalchemy.exc import IntegrityError

from infra.persistence.postgres.models.model_connection import ModelConnectionORM
from model_connections.repositories.model_connection_repository import (
    ModelConnectionRepository,
)

pytestmark = pytest.mark.anyio


async def _insert(session_factory, *, connection_id: str, enabled: bool):
    now = datetime.now(timezone.utc)
    async with session_factory.begin() as database:
        database.add(
            ModelConnectionORM(
                connection_id=connection_id,
                display_name=connection_id,
                base_url="https://model.example.invalid/v1",
                model=f"model-{connection_id}",
                api_key_ciphertext=encrypt_api_key(bytes(range(32)), connection_id, "synthetic-test-value"),
                enabled=enabled,
                context_window_tokens=65536,
                max_output_tokens=8192,
                request_timeout_seconds=30,
                created_at=now,
                updated_at=now,
            )
        )


async def test_same_provider_can_offer_multiple_models(postgres_session_factory):
    await _insert(postgres_session_factory, connection_id="lab-b", enabled=True)
    await _insert(postgres_session_factory, connection_id="lab-a", enabled=True)
    repository = ModelConnectionRepository()

    enabled = await repository.list_enabled()
    assert [item.connection_id for item in enabled] == ["lab-a", "lab-b"]
    assert enabled[0].base_url == enabled[1].base_url
    assert [item.model for item in enabled] == ["model-lab-a", "model-lab-b"]
    assert await repository.read("lab-a") == enabled[0]
    assert await repository.read_enabled("lab-b") == enabled[1]


@pytest.mark.parametrize("enabled", [True, False])
async def test_connection_id_is_unique_regardless_of_enabled(
    postgres_session_factory, enabled
):
    await _insert(postgres_session_factory, connection_id="lab-a", enabled=enabled)
    with pytest.raises(IntegrityError):
        await _insert(postgres_session_factory, connection_id="lab-a", enabled=not enabled)

    repository = ModelConnectionRepository()
    current = await repository.read("lab-a")
    assert current is not None and current.enabled is enabled


async def test_missing_and_disabled_connections_are_not_selectable(postgres_session_factory):
    repository = ModelConnectionRepository()
    assert await repository.list_enabled() == ()
    assert await repository.read_enabled("missing") is None
    assert await repository.read("missing") is None

    await _insert(postgres_session_factory, connection_id="lab-a", enabled=False)
    assert await repository.list_enabled() == ()
    assert await repository.read_enabled("lab-a") is None
    disabled = await repository.read("lab-a")
    assert disabled is not None and disabled.enabled is False


async def test_priority_orders_enabled_models_with_stable_name_and_id_ties(postgres_session_factory):
    from sqlalchemy import update

    await _insert(postgres_session_factory, connection_id="lab-c", enabled=True)
    await _insert(postgres_session_factory, connection_id="lab-b", enabled=True)
    await _insert(postgres_session_factory, connection_id="lab-a", enabled=True)
    await _insert(postgres_session_factory, connection_id="disabled", enabled=False)
    async with postgres_session_factory.begin() as database:
        await database.execute(update(ModelConnectionORM).values(priority=100))
        await database.execute(update(ModelConnectionORM).where(
            ModelConnectionORM.connection_id.in_(("lab-b", "lab-c")),
        ).values(display_name="Preferred", priority=200))
        await database.execute(update(ModelConnectionORM).where(
            ModelConnectionORM.connection_id == "disabled",
        ).values(priority=1000))
    repository = ModelConnectionRepository()
    assert [row.connection_id for row in await repository.list_enabled()] == [
        "lab-b", "lab-c", "lab-a",
    ]


@pytest.mark.parametrize("postgres_sync_engine", ["head"], indirect=True)
def test_priority_migration_preserves_existing_connections(postgres_sync_engine):
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text
    config = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    with postgres_sync_engine.begin() as database:
        # Reconstruct the exact pre-priority table rather than downgrade through
        # the intentionally irreversible external-identity/credential cutovers.
        database.execute(text("DROP TABLE model_assignments"))
        database.execute(text("DROP TABLE model_connection_audit"))
        database.execute(text("DROP TABLE model_connections CASCADE"))
        database.execute(text("""
            CREATE TABLE model_connections (
                connection_id varchar(64) PRIMARY KEY, display_name text NOT NULL,
                base_url text NOT NULL, model text NOT NULL, api_key_ref text,
                enabled boolean NOT NULL DEFAULT false,
                context_window_tokens integer, max_output_tokens integer,
                request_timeout_seconds double precision,
                created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL
            )
        """))
        database.execute(text("CREATE INDEX ix_model_connections_enabled ON model_connections(enabled)"))
        database.execute(text("""
            INSERT INTO model_connections(connection_id,display_name,base_url,model,enabled,created_at,updated_at)
            VALUES ('existing','Existing model','https://model.example.invalid/v1','model-existing',true,now(),now())
        """))
        config.attributes["connection"] = database
        command.stamp(config, "20261101_0092")
        command.upgrade(config, "head")
        row = database.execute(text("SELECT model,enabled,priority,version FROM model_connections WHERE connection_id='existing'")).one()
        assert tuple(row) == ("model-existing", True, 0, 1)
