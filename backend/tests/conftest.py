from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from infra.persistence.file.object_store import FileObjectStore
from sqlalchemy import inspect
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.support.postgres_schema import isolated_schema


@pytest.fixture(scope="session")
def postgres_test_url():
    database_url = os.getenv("LENS_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("LENS_TEST_DATABASE_URL is not configured")
    return make_url(database_url)


def _migrate(engine, revision):
    config = Config(str(ROOT / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


@pytest.fixture(scope="session")
def postgres_runtime_schema(postgres_test_url):
    with isolated_schema(postgres_test_url) as engine:
        _migrate(engine, "head")
        inspector = inspect(engine)
        schema = inspector.default_schema_name
        quote = engine.dialect.identifier_preparer.quote
        tables = ", ".join(
            f"{quote(schema)}.{quote(name)}"
            for name in inspector.get_table_names(schema=schema)
            if name != "alembic_version"
        )
        yield engine, tables


@pytest.fixture
def postgres_sync_engine(request, postgres_test_url):
    # Schema-changing tests explicitly request a revision (or an empty base).
    if hasattr(request, "param"):
        with isolated_schema(postgres_test_url) as engine:
            if request.param != "base":
                _migrate(engine, request.param)
            yield engine
        return

    engine, tables = request.getfixturevalue("postgres_runtime_schema")
    try:
        yield engine
    finally:
        # API and concurrency tests commit on independent connections. Never
        # cascade to tables outside the worker's own migrated schema.
        with engine.begin() as connection:
            connection.exec_driver_sql(f"TRUNCATE {tables} RESTART IDENTITY")


@pytest.fixture
def postgres_session_factory(postgres_sync_engine, monkeypatch):
    # TestClient and asyncio.run may use different loops within the same test.
    engine = create_async_engine(postgres_sync_engine.url, poolclass=NullPool)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        # Web startup configures the same native factory as the repositories.
        # Keep its engine inside this test's isolated PostgreSQL database.
        monkeypatch.setenv(
            "LENS_DATABASE_URL",
            postgres_sync_engine.url.render_as_string(hide_password=False),
        )
        monkeypatch.setattr("main.build_database_engine", lambda _settings: engine)
        monkeypatch.setattr("infra.persistence.database.AsyncSessionLocal", factory)
        monkeypatch.setattr(
            "research.application.results.experiment_query_service.AsyncSessionLocal",
            factory,
        )
        monkeypatch.setattr(
            "research.application.authoring.paper_experiment_authoring_service.AsyncSessionLocal",
            factory,
        )
        monkeypatch.setattr(
            "conversation.repositories.conversation_repository.AsyncSessionLocal", factory,
        )
        monkeypatch.setattr(
            "agent_core.repositories.agent_task_repository.AsyncSessionLocal", factory,
        )
        monkeypatch.setattr(
            "document.application.preparation_runner.AsyncSessionLocal", factory
        )
        monkeypatch.setattr(
            "research.discovery.application.discovery_service.AsyncSessionLocal",
            factory,
        )

        monkeypatch.setattr(
            "model_connections.repositories.model_connection_repository.AsyncSessionLocal", factory
        )
        monkeypatch.setattr(
            "document.repositories.document_repository.AsyncSessionLocal", factory
        )
        monkeypatch.setattr(
            "document.repositories.source_repository.AsyncSessionLocal", factory
        )
        monkeypatch.setattr(
            "research.discovery.repositories.paper_map_repository.AsyncSessionLocal", factory
        )
        monkeypatch.setattr(
            "document.repositories.profile_repository.AsyncSessionLocal", factory
        )
        monkeypatch.setattr(
            "workspace.repositories.workspace_repository.AsyncSessionLocal", factory
        )
        monkeypatch.setattr("conversation.feedback.repository.AsyncSessionLocal", factory)
        yield factory
    finally:
        engine.sync_engine.dispose()


@pytest.fixture(autouse=True)
def _patch_domain_model_extractors(monkeypatch):
    from document.application import profile_extraction as extraction
    from tests.support.fake_domain_model_extractor import FakeDomainModelExtractor

    fake = FakeDomainModelExtractor()
    monkeypatch.setattr(
        extraction, "build_default_document_profile_extractor", lambda: fake
    )


@pytest.fixture
def identity_subjects(postgres_session_factory):
    from tests.support.identity import subjects

    return subjects


@pytest.fixture
def workspace_files(tmp_path, monkeypatch):
    from infra.persistence.file import workspace_files as workspace_module

    workspace = workspace_module.FileWorkspace(tmp_path / "workspaces")
    monkeypatch.setattr(workspace_module, "Workspace", workspace, raising=False)
    return workspace


@pytest.fixture
def object_store(workspace_files, monkeypatch):
    from infra.persistence.file import object_store as store_module

    store = FileObjectStore(workspace_files.root_dir)
    monkeypatch.setattr(store_module, "Store", store, raising=False)
    return store




@pytest.fixture
def workspace_service(postgres_session_factory):
    from workspace.application import workspace_service
    from workspace.repositories.workspace_repository import WorkspaceRepository

    workspace_service.WorkspaceRepo = WorkspaceRepository()
    return workspace_service


@pytest.fixture(autouse=True)
def _isolate_application_module_dependencies(monkeypatch):
    """Restore singleton dependencies used by the active result and discovery paths."""
    import document.application.profile_service as document_profile_service
    import research.application.results.experiment_analysis_writer as experiment_analysis_writer
    import research.application.results.experiment_finding_synthesis as experiment_finding_synthesis
    import research.application.results.experiment_query_service as experiment_query_service
    import research.application.objectives.objective_authoring_service as objective_authoring_service
    import research.discovery.application.candidate_formation as candidate_formation
    import research.discovery.application.discovery_service as discovery_service
    import research.discovery.application.input_service as objective_input_service
    import research.application.authoring.paper_experiment_authoring_service as paper_experiment_authoring_service
    import workspace.application.workspace_service as workspace_service
    import document.application.preparation_runner as document_preparation_service
    import document.application.markdown as document_markdown_service
    import document.application.references as source_reference_service
    import document.application.reference_workflow as reference_workflow_service
    import document.application.import_service as source_import_service
    from workspace.application import agent_workspace_service as workspace_context
    from conversation.agent.tools import objective as objective_candidate
    from conversation.agent.capabilities import objective_proposal
    from document.controllers import document_routes, reference_routes
    from research.controllers import paper_experiment_routes
    from workspace.controllers import workspace_routes

    dependencies = (
        (workspace_context, ["workspace_service", "ObjectiveRepo", "ProfileRepo", "PaperMapRepo", "SourceRepo"]),
        (objective_candidate, ["objective_authoring_service"]),
        (objective_proposal, ["workspace_service", "ObjectiveRepo", "PaperMapRepo"]),
        (document_profile_service, ["ProfileRepo", "SourceRepo", "workspace_service"]),
        (experiment_analysis_writer, ["ExperimentAnalysisRepo", "PaperExperimentRepo", "experiment_finding_synthesis_service"]),
        (experiment_finding_synthesis, []),
        (experiment_query_service, ["workspace_service", "ComparisonGroupRepo", "ExperimentFindingRepo", "ObjectiveExperimentSelectionRepo", "ObjectiveRepo", "PaperExperimentRepo"]),
        (objective_authoring_service, ["ObjectiveRepo", "workspace_service", "experiment_query_service"]),
        (candidate_formation, []),
        (discovery_service, ["workspace_service", "ObjectiveRepo", "candidate_formation", "input_service"]),
        (objective_input_service, ["PaperMapRepo", "DocumentRepo", "ProfileRepo", "SourceRepo", "paper_research_map_service"]),
        (paper_experiment_authoring_service, ["SourceRepo", "workspace_service", "experiment_analysis_writer"]),
        (workspace_service, ["WorkspaceRepo"]),
        (document_markdown_service, ["SourceRepo", "workspace_service"]),
        (document_preparation_service, ["ProfileRepo", "SourceRepo", "workspace_service", "document_profile_service"]),
        (source_reference_service, []),
        (reference_workflow_service, ["SourceRepo", "workspace_service"]),
        (source_import_service, ["WorkspaceRepo"]),
        (document_routes, ["document_profile_service", "markdown", "archive"]),
        (paper_experiment_routes, ["experiment_query_service"]),
        (workspace_routes, ["workspace_service", "source_archive_service", "source_import_service"]),
        (reference_routes, ["reference_workflow_service"]),
    )
    for module, names in dependencies:
        for name in names:
            value = getattr(module, name, None)
            if isinstance(value, set):
                value = set(value)
            monkeypatch.setattr(module, name, value, raising=False)


@pytest.fixture(autouse=True)
def _external_identity_transport(monkeypatch):
    from infra.identity import client
    from tests.support.identity import subjects

    subjects.users.clear()
    subjects.tokens.clear()
    monkeypatch.setattr(client, "Client", subjects, raising=False)
    monkeypatch.setattr(client, "IdentityClient", lambda: subjects)


@pytest.fixture(autouse=True)
def model_master_key(tmp_path, monkeypatch):
    from infra.llm.model_credentials import load_master_key
    path = tmp_path / "model-key"
    path.write_bytes(bytes(range(32)))
    monkeypatch.setenv("LENS_MODEL_KEY_FILE", str(path))
    load_master_key.cache_clear()
    yield
    load_master_key.cache_clear()
