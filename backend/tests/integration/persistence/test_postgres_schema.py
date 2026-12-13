"""Regression checks for a shared test database with real committed writes."""

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url

from tests.support.postgres_schema import isolated_schema


def test_rejects_runtime_database_before_connecting():
    with pytest.raises(ValueError, match=r"\*_test"):
        with isolated_schema(make_url("postgresql+psycopg://localhost/lens")):
            pytest.fail("opened a runtime database")


def test_failed_migration_only_removes_its_own_schema(postgres_test_url):
    with isolated_schema(postgres_test_url) as outer:
        with outer.begin() as db:
            db.exec_driver_sql("CREATE TABLE users (id integer PRIMARY KEY)")
            db.exec_driver_sql("INSERT INTO users VALUES (1)")
        with pytest.raises(RuntimeError, match="migration failed"):
            with isolated_schema(outer.url) as inner:
                name = inspect(inner).default_schema_name
                assert name.startswith("lens_backend_")
                assert not inspect(inner).has_table("users")
                with inner.begin() as db:
                    db.exec_driver_sql("CREATE TABLE users (id integer PRIMARY KEY)")
                raise RuntimeError("migration failed")
        assert not inspect(outer).has_schema(name)
        with outer.connect() as db:
            assert db.exec_driver_sql("SELECT id FROM users").scalar_one() == 1


@pytest.mark.anyio
@pytest.mark.parametrize("attempt", [1, 2])
async def test_commits_are_visible_but_do_not_leak_between_cases(
    postgres_session_factory, postgres_sync_engine, attempt
):
    schema = inspect(postgres_sync_engine).default_schema_name
    assert schema.startswith("lens_backend_")
    async with postgres_session_factory.begin() as db:
        assert await db.scalar(text("SELECT current_schema()")) == schema
        await db.execute(
            text(
                "INSERT INTO workspaces (workspace_id, owner_user_id, name, status, "
                "created_at, updated_at) VALUES ('repeat', 'owner', :name, 'idle', now(), now())"
            ),
            {"name": str(attempt)},
        )
    with postgres_sync_engine.connect() as db:
        assert db.exec_driver_sql("SELECT name FROM workspaces").scalar_one() == str(
            attempt
        )
