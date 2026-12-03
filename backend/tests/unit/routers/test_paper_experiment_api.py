from __future__ import annotations

from main import create_app


def test_experiment_projection_routes_are_registered_without_retired_analysis_api() -> None:
    app = create_app()
    routes = {
        (method, route.path)
        for route in app.routes
        if hasattr(route, "methods")
        for method in route.methods
    }

    assert (
        "GET",
        "/api/v1/workspaces/{workspace_id}/objectives/{objective_id}/experiment-analysis",
    ) in routes
    assert (
        "GET",
        "/api/v1/workspaces/{workspace_id}/objectives/{objective_id}/experiment-analysis/export",
    ) in routes
    assert (
        "POST",
        "/api/v1/workspaces/{workspace_id}/research-work-items",
    ) in routes
    assert (
        "GET",
        "/api/v1/research-work-items/{work_item_id}/tasks/{task_id}/events",
    ) in routes
    assert (
        "POST",
        "/api/v1/workspaces/{workspace_id}/objectives/{objective_id}/analysis",
    ) not in routes
    assert (
        "GET",
        "/api/v1/workspaces/{workspace_id}/objectives/{objective_id}/findings",
    ) not in routes


def test_retired_objective_analysis_request_contract_is_absent() -> None:
    app = create_app()
    assert "/api/v1/workspaces/{workspace_id}/objectives/{objective_id}/analysis" not in app.openapi()["paths"]
