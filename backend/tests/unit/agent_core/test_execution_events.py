from agent_core.application.execution_events import operation_activity
from agent_core.domain.models import Operation


def test_operation_activity_projects_source_result_without_raw_arguments():
    activity = operation_activity(
        Operation(
            operation_id="op-1",
            task_id="task-1",
            name="read_source",
            arguments_digest="a" * 64,
            status="succeeded",
            arguments={"document_id": "private-doc", "source_ref": "methods"},
            result={
                "status": "succeeded",
                "data": {
                    "document_title": "Paper A",
                    "heading_path": "Methods",
                    "page": 8,
                    "content": "The hold time was 30 minutes.",
                },
            },
        )
    )

    assert activity == {
        "summary": "Read Paper A · Methods · p. 8",
        "context": "Paper A · Methods · p. 8",
        "excerpt": "The hold time was 30 minutes.",
        "result_truncated": False,
        "artifacts": [],
    }


def test_operation_activity_marks_long_results_as_truncated():
    activity = operation_activity(
        Operation(
            operation_id="op-2",
            task_id="task-1",
            name="inspect_table",
            arguments_digest="b" * 64,
            status="succeeded",
            result={
                "status": "succeeded",
                "data": {
                    "table_ref": "table-3",
                    "content": "x" * 700,
                },
            },
        )
    )

    assert len(activity["excerpt"]) == 520
    assert activity["result_truncated"] is True


def test_operation_activity_projects_safe_resource_and_image_artifacts():
    activity = operation_activity(
        Operation(
            operation_id="op-3",
            task_id="task-1",
            name="read_source",
            arguments_digest="c" * 64,
            status="succeeded",
            result={
                "status": "succeeded",
                "data": {
                    "document_title": "Paper A",
                    "heading_path": "Methods",
                    "page": 8,
                    "images": [
                        {
                            "src": "/api/v1/workspaces/ws-1/documents/doc-a/figures/fig-1",
                            "alt": "Process diagram",
                        },
                        {"src": "https://example.com/private.png", "alt": "Private"},
                    ],
                },
                "resource_refs": [
                    {
                        "resource_type": "source",
                        "resource_id": "doc-a:methods",
                        "href": "/workspaces/ws-1/documents/doc-a?source_ref=methods",
                    },
                    {
                        "resource_type": "source",
                        "resource_id": "private",
                        "href": "https://example.com/private",
                    },
                ],
            },
        )
    )

    artifacts = activity["artifacts"]
    assert len(artifacts) == 2
    assert artifacts[0] == {
        "artifact_id": artifacts[0]["artifact_id"],
        "kind": "source",
        "title": "Paper A · Methods",
        "summary": "Read Paper A · Methods · p. 8",
        "href": "/workspaces/ws-1/documents/doc-a?source_ref=methods",
        "image_url": None,
        "alt": None,
        "page": 8,
        "heading_path": "Methods",
        "caption": None,
    }
    assert artifacts[1] == {
        "artifact_id": artifacts[1]["artifact_id"],
        "kind": "image",
        "title": "Process diagram",
        "summary": "Image from Paper A",
        "href": "/api/v1/workspaces/ws-1/documents/doc-a/figures/fig-1",
        "image_url": "/api/v1/workspaces/ws-1/documents/doc-a/figures/fig-1",
        "alt": "Process diagram",
        "page": 8,
        "heading_path": "Methods",
        "caption": None,
    }
    assert all(str(item["artifact_id"]).startswith("artifact_") for item in artifacts)


def test_operation_activity_does_not_project_artifacts_for_failed_results():
    activity = operation_activity(
        Operation(
            operation_id="op-4",
            task_id="task-1",
            name="read_source",
            arguments_digest="d" * 64,
            status="failed",
            error_code="source_unavailable",
            result={
                "status": "failed",
                "error_code": "source_unavailable",
                "data": {
                    "images": [
                        {"src": "/workspaces/ws-1/documents/doc-a/figure.png"}
                    ]
                },
            },
        )
    )

    assert activity["artifacts"] == []


def test_inspect_table_preserves_source_link_with_table_presentation():
    href = "/workspaces/ws-1/documents/doc-a?view=parsed-paper&source_ref=t1"
    activity = operation_activity(Operation(
        "op-table", "task-1", "inspect_table", "a" * 64, "succeeded",
        result={
            "data": {"table_ref": "t1", "caption": "Table 1", "table_markdown": "| Group | HV |"},
            "resource_refs": [{"resource_type": "source", "resource_id": "doc-a:t1", "href": href}],
        },
    ))
    artifact, = activity["artifacts"]
    assert (artifact["kind"], artifact["title"], artifact["href"]) == ("table", "Table 1", href)
    assert activity["excerpt"] == "| Group | HV |"
