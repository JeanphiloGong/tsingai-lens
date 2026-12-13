"""Own a private PostgreSQL namespace, including connections opened from the URL."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.engine import URL, Engine
from sqlalchemy.schema import CreateSchema, DropSchema


@contextmanager
def isolated_schema(url: URL) -> Iterator[Engine]:
    if url.drivername != "postgresql+psycopg" or not (url.database or "").endswith(
        "_test"
    ):
        raise ValueError("Expected a postgresql+psycopg *_test database")
    name = f"lens_backend_{uuid4().hex}"
    with ExitStack() as cleanup:
        admin = create_engine(url, isolation_level="AUTOCOMMIT")
        cleanup.callback(admin.dispose)
        owner = cleanup.enter_context(admin.connect())
        if (
            owner.exec_driver_sql("SELECT current_database()").scalar_one()
            != url.database
        ):
            raise ValueError("Unexpected test database")
        owner.execute(CreateSchema(name))
        cleanup.callback(owner.execute, DropSchema(name, cascade=True))

        # Keep the schema in the URL for async sessions and independent clients.
        scoped = url.update_query_dict({"options": f"-csearch_path={name}"})
        engine = create_engine(scoped)
        cleanup.callback(engine.dispose)
        with engine.connect() as connection:
            if connection.exec_driver_sql("SHOW search_path").scalar_one() != name:
                raise RuntimeError("Test schema is not active")
        yield engine
