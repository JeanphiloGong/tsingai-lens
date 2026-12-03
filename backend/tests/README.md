Backend test layout:

- `unit/` covers isolated behavior by module boundary such as services, repositories, routers, and support utilities.
- `integration/` covers multi-module flows such as API wiring, Pipeline Run execution, and processing pipelines.
- `e2e/` is reserved for transport-level and websocket scenarios.
- `load/` holds performance and traffic simulation entry points.
- `fixtures/` holds small tracked fixture guidance and local-only fixture
  entry points. Large expert gold-set PDFs and CSV exports belong under the
  git-ignored `fixtures/local_expert_gold/` path.

The directory structure mirrors the target test module layout so new tests can be added without growing a single flat bucket.

Research workflow tests follow their application responsibilities under
`unit/` and `integration/research/`:

- `test_paper_research_map_service.py` covers per-document research maps.
- `tests/unit/research/discovery/` covers prepared input resolution and
  candidate formation.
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
.venv/bin/python -m pytest -q tests/unit/services/test_document_preparation_service.py
.venv/bin/python -m pytest -q tests/unit/application/test_paper_research_map_service.py
.venv/bin/python -m pytest -q tests/unit/application/test_research_agent_runner.py
```

For the complete suite, use `.venv/bin/python -m pytest -q tests`. Database-backed
service and repository tests require `LENS_TEST_DATABASE_URL` to name a dedicated `*_test` database
using the `postgresql+psycopg` driver. They reset that database's schema and run
migrations; never point them at development or production data. Without the
test URL, PostgreSQL cases are skipped, which is not storage acceptance.
Both unit and integration directories use the PostgreSQL fixtures in
`tests/conftest.py`. Each test receives a migrated, isolated database schema;
the fixtures reset only the explicitly configured test database. The async
engine uses `NullPool` so synchronous API tests and asynchronous service calls
can use their own event loops. Model and parser responses may remain deterministic
test inputs; no reusable in-memory repositories are maintained.

See [Objective Analysis Verification](objective-analysis-verification.md) for
the four-paper flow, real P002 Source fixture, numeric table regressions, and
the limits of deterministic model doubles.
