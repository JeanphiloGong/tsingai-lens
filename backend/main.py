import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from time import perf_counter

from infra.identity import client as identity
from infra.persistence.database import (
    DatabaseSettings,
    build_database_engine,
)
from infra.persistence import database
from infra.persistence.file import workspace_files, object_store

from config import DATA_DIR
from controllers.models import catalog_routes as model_connections
from document.controllers import document_routes as documents
from controllers.core import finding_review_routes as finding_review
from controllers.core import paper_experiment_routes as paper_experiments
from research.controllers import objective_routes as research_objectives
from research.controllers import work_item_routes
from controllers.exception_router import (
    general_exception_handler,
    http_exception_handler,
    project_exception_handler,
    request_validation_handler,
)
from controllers.goal import experiment_plan_routes as experiment_plans
from controllers.goal import goal_routes as goals
from controllers.source import workspace_routes as workspaces
from pipeline.controllers import pipeline_run_routes as pipeline_runs
from document.controllers import reference_routes as references
from conversation.controllers.routes import conversation_error_handler, conversation_router
from conversation.controllers.errors import ConversationInputError
from conversation.feedback.repository import FeedbackTargetInvalid
from conversation.repositories.scope import ConversationNotFound
from conversation.repositories.conversation_repository import (
    ConversationPathConflict,
    ConversationWriteConflict,
)
from conversation.agent.controllers.routes import agent_router, task_error_handler
from agent_core.repositories.agent_task_repository import (
    CheckpointConflict,
    OperationDecisionConflict,
    TaskBusyError,
    TaskNotFound,
    TaskResumeConflict,
)
from controllers import agent_training_data_routes
from exceptions import ProjectException, RequestInvalidException
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from utils.logger import (
    REQUEST_ID_HEADER,
    bind_request_id,
    bind_user_id,
    clear_request_id,
    clear_user_id,
    resolve_request_id,
    setup_logger,
)
from utils.response import ApiResponse

logger = setup_logger("lens")

PUBLIC_API_PREFIX = "/api"
PUBLIC_API_V1_PREFIX = f"{PUBLIC_API_PREFIX}/v1"
MODEL_ADMIN_PATHS = (
    f"{PUBLIC_API_V1_PREFIX}/admin/model-connections",
    f"{PUBLIC_API_V1_PREFIX}/admin/model-connection-audit",
    f"{PUBLIC_API_V1_PREFIX}/admin/model-assignments",
)


def _parse_cors_allowed_origins() -> list[str]:
    raw = os.getenv("CORS_ALLOWED_ORIGINS", "").strip()
    if not raw:
        return []
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


@asynccontextmanager
async def lifespan(_application: object | None = None) -> AsyncIterator[None]:
    async with AsyncExitStack() as cleanup:
        database_engine = build_database_engine(DatabaseSettings())
        cleanup.push_async_callback(database_engine.dispose)
        database.engine = database_engine
        database.AsyncSessionLocal.configure(bind=database_engine)
        workspace_files.Workspace = workspace_files.FileWorkspace(DATA_DIR / "workspaces")
        object_store.Store = object_store.FileObjectStore(
            workspace_files.Workspace.root_dir
        )
        from infra.llm.model_credentials import decrypt_api_key, load_master_key
        from infra.persistence.postgres.models.model_connection import ModelConnectionORM
        from sqlalchemy import select

        master_key = load_master_key()
        async with database.AsyncSessionLocal() as session:
            encrypted = (await session.execute(select(
                ModelConnectionORM.connection_id, ModelConnectionORM.api_key_ciphertext,
            ))).all()
        for connection_id, ciphertext in encrypted:
            if ciphertext is not None:
                decrypt_api_key(master_key, connection_id, ciphertext)
        identity.Client = identity.IdentityClient()
        cleanup.push_async_callback(identity.Client.close)
        yield


def configure_middleware(app: FastAPI) -> None:
    """Install CORS and request-correlation middleware."""

    cors_allowed_origins = _parse_cors_allowed_origins()
    app.add_middleware(
        CORSMiddleware,
        # Same-origin deployment does not require wildcard cross-origin access.
        # Configure explicit origins via `CORS_ALLOWED_ORIGINS` when needed.
        allow_origins=cors_allowed_origins,
        allow_credentials=bool(cors_allowed_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        path = request.url.path
        model_admin = any(
            path == prefix or path.startswith(prefix + "/")
            for prefix in MODEL_ADMIN_PATHS
        )
        request.state.model_admin = model_admin
        incoming_request_id = request.headers.get(REQUEST_ID_HEADER)
        request_id, reused_incoming_id = resolve_request_id(incoming_request_id)
        token = bind_request_id(request_id)
        request.state.request_id = request_id
        start_time = perf_counter()
        logger.info(
            "HTTP request started method=%s path=%s",
            request.method,
            request.url.path,
        )
        if incoming_request_id and not reused_incoming_id:
            logger.warning(
                "Invalid incoming request id replaced path=%s original_request_id=%r effective_request_id=%s",
                request.url.path,
                incoming_request_id,
                request_id,
            )

        try:
            try:
                if model_admin and request.method != "GET":
                    body = bytearray()
                    async for chunk in request.stream():
                        if len(body) + len(chunk) > 16384:
                            raise RequestInvalidException(data={"code": "invalid_request"})
                        body.extend(chunk)
                    request._body = bytes(body)
                response = await call_next(request)
            except RequestInvalidException as exc:
                response = await project_exception_handler(request, exc)
            except Exception as exc:
                if not model_admin:
                    logger.exception("HTTP request failed method=%s path=%s", request.method, path)
                    raise
                response = await general_exception_handler(request, exc)
            if model_admin:
                response.headers["Cache-Control"] = "no-store"
            response.headers[REQUEST_ID_HEADER] = request_id
            bind_user_id(getattr(request.state, "user_id", ""))
            duration_ms = (perf_counter() - start_time) * 1000
            logger.info(
                "HTTP request finished method=%s path=%s status_code=%s duration_ms=%.2f",
                request.method,
                request.url.path,
                response.status_code,
                duration_ms,
            )
            return response
        finally:
            clear_user_id()
            clear_request_id(token)


def register_routes(app: FastAPI) -> None:
    """Register the public Lens API routers."""

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    app.include_router(workspaces.workspace_router, prefix=PUBLIC_API_V1_PREFIX)
    app.include_router(work_item_routes.router, prefix=PUBLIC_API_V1_PREFIX)
    app.include_router(references.reference_router, prefix=PUBLIC_API_V1_PREFIX)
    app.include_router(goals.goal_router, prefix=PUBLIC_API_V1_PREFIX)
    app.include_router(
        experiment_plans.experiment_plan_router, prefix=PUBLIC_API_V1_PREFIX
    )
    app.include_router(conversation_router, prefix=PUBLIC_API_V1_PREFIX)
    app.include_router(agent_router, prefix=PUBLIC_API_V1_PREFIX)
    app.include_router(agent_training_data_routes.router, prefix=PUBLIC_API_V1_PREFIX)
    app.include_router(
        model_connections.model_connection_router, prefix=PUBLIC_API_V1_PREFIX
    )
    from controllers.models.admin_assignment_routes import admin_assignment_router
    from controllers.models.admin_connection_routes import admin_model_router
    app.include_router(admin_model_router, prefix=PUBLIC_API_V1_PREFIX)
    app.include_router(admin_assignment_router, prefix=PUBLIC_API_V1_PREFIX)
    app.include_router(pipeline_runs.pipeline_run_router, prefix=PUBLIC_API_V1_PREFIX)
    app.include_router(documents.document_router, prefix=PUBLIC_API_V1_PREFIX)
    app.include_router(
        research_objectives.research_objective_router, prefix=PUBLIC_API_V1_PREFIX
    )
    app.include_router(
        finding_review.finding_review_router, prefix=PUBLIC_API_V1_PREFIX
    )
    app.include_router(
        paper_experiments.paper_experiment_router, prefix=PUBLIC_API_V1_PREFIX
    )


def create_app() -> FastAPI:
    app = FastAPI(
        title="TsingAI-Lens API",
        responses={
            "default": {
                "model": ApiResponse[dict],
                "description": "Business errors use the JSON envelope under HTTP 200.",
            }
        },
        version="0.13.21",
        docs_url=f"{PUBLIC_API_PREFIX}/docs",
        redoc_url=f"{PUBLIC_API_PREFIX}/redoc",
        openapi_url=f"{PUBLIC_API_PREFIX}/openapi.json",
        lifespan=lifespan,
    )
    configure_middleware(app)
    app.add_exception_handler(ProjectException, project_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, request_validation_handler)
    app.add_exception_handler(Exception, general_exception_handler)
    for error in (
        ConversationNotFound,
        ConversationPathConflict,
        ConversationWriteConflict,
        FeedbackTargetInvalid,
        ConversationInputError,
    ):
        app.add_exception_handler(error, conversation_error_handler)
    for error in (
        TaskNotFound,
        CheckpointConflict,
        OperationDecisionConflict,
        TaskResumeConflict,
        TaskBusyError,
    ):
        app.add_exception_handler(error, task_error_handler)
    register_routes(app)
    return app


app = create_app()
