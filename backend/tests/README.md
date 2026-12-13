Backend test layout:

- `unit/` covers isolated behavior by module boundary such as services, repositories, routers, and support utilities.
- `integration/` covers multi-module flows such as API wiring, Agent Task
  recovery, document preparation, and Research publication.
- `e2e/` is reserved for transport-level and websocket scenarios.
- `load/` holds performance and traffic simulation entry points.
- `fixtures/` holds small tracked fixture guidance and local-only fixture
  entry points. Large expert gold-set PDFs and CSV exports belong under the
  git-ignored `fixtures/local_expert_gold/` path.

The directory structure mirrors the target test module layout so new tests can be added without growing a single flat bucket.

Research workflow tests follow their application responsibilities under
`unit/` and `integration/research/`:

- `tests/unit/research/discovery/` covers per-document research maps and
  prepared input resolution.
- The discovery tests also cover candidate formation.
- `tests/unit/research/test_paper_experiment_service.py` covers incremental
  PaperExperiment drafts and revision handoff.
- `tests/unit/research/test_task_execution_service.py` covers completed Task
  output acceptance and Work Item stage handoff.
- `tests/integration/research/` covers Work Item ownership, discovery, Task
  association, and PostgreSQL revision lineage.

The retired objective-scoped evidence and review tests were removed with their
runtime owners. Historical migration tests remain under `integration/migration`
and assert only that old databases can reach the current schema.

## Run A Focused Check

Run commands from `backend/` with the existing development environment:

```bash
.venv/bin/python -m pytest -q tests/unit/research/discovery/test_input_service.py
.venv/bin/python -m pytest -q tests/unit/research/test_paper_experiment_service.py
.venv/bin/python -m pytest -q tests/unit/research/test_task_execution_service.py
```

For the complete suite, use `.venv/bin/python -m pytest -q tests`.

## Shared PostgreSQL test database

Create one disposable `lens_test` database, separate from both running services.
The test role needs `CONNECT` and `CREATE` on that database, not `CREATEDB`.
Use `postgresql+psycopg://` for `LENS_TEST_DATABASE_URL` and `postgres://` for
the [user-service test URL](../../user-service/README.md#test) with the same
host, port and database. Only names ending in `_test` are accepted. Missing
test URLs skip PostgreSQL checks and do not prove storage acceptance.

```bash
.venv/bin/python -m pytest -q tests/integration/persistence/test_postgres_schema.py tests/integration/test_workspace_graph.py
```

`tests/conftest.py` migrates one private `lens_backend_*` schema per pytest
worker. Connections use only that schema, including async `NullPool` connections
on other event loops. Tests can commit: teardown truncates the worker's own
application tables and resets sequences, retaining `alembic_version`. It never
resets `public`. The worker removes its schema at session teardown.

Tests that change DDL must request a **private per-test schema** using
`@pytest.mark.parametrize("postgres_sync_engine", ["base"], indirect=True)`.
Use `base` for an empty schema, a revision ID for historical data, or `head`
to change the latest schema. Identity import tests use two temporary schemas
in the same database. No manual migration of `public` is required.

See [Objective Analysis Verification](objective-analysis-verification.md) for
the four-paper flow, real P002 Source fixture, numeric table regressions, and
the limits of deterministic model doubles.
