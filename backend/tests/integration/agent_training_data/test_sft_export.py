import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from agent_training_data.sft import export_service
from infra.identity import client as identity
from infra.persistence.postgres.models.training_data import (
    SftExportRunORM,
    TrainingDataCandidateORM,
)
from main import app

pytestmark = pytest.mark.anyio
COMPLETED_AT = datetime(2026, 12, 6, tzinfo=UTC)
EXPORT_API = "/api/v1/sft/exports"
QUESTION = "Compare the reported scan speeds."
ANSWER = "Paper A reports a higher scan speed."


class ExportIdentity:
    async def check(self, token, permission_code):
        return token == "exporter" and permission_code in {"training_data.export", "training_data.read"}

    async def resolve_session(self, token):
        return {"user_id": token, "email": "operator@example.test"}


def candidate(candidate_id, *, family="evidence_qa", completed_at=COMPLETED_AT, excluded=False):
    output_id = f"answer-{candidate_id}"
    return TrainingDataCandidateORM(
        candidate_id=candidate_id,
        task_id="task-scan-speed",
        output_id=output_id,
        processing_revision=1,
        status="excluded" if excluded else "ready",
        normalized_payload={
            "messages": [
                {"role": "user", "content": QUESTION},
                {"message_id": output_id, "role": "assistant", "content": ANSWER},
                {"role": "user", "content": "Unrelated later question"},
            ],
            "citations": [{"source_ref": "methods-a", "document_id": "paper-a"}],
            "tools": [{"name": "read_source", "arguments": {"api_key": "test-only-value"}}],
        },
        feedback=[{"comment": "Written by researcher@example.test"}],
        decision={"status": "eligible"},
        redactions=[],
        exclusions=[{"code": "invalid_citation"}] if excluded else [],
        completed_at=completed_at,
        task_family=family,
        created_at=completed_at,
        updated_at=completed_at,
    )


@pytest.mark.parametrize(("byte_limit", "mode"), [(50 * 1024 * 1024, "stream"), (0, "object")])
async def test_preview_freeze_and_download(
    postgres_session_factory, object_store, monkeypatch, byte_limit, mode
):
    monkeypatch.setattr(identity, "Client", ExportIdentity())
    monkeypatch.setattr(export_service, "STREAM_LIMIT_BYTES", byte_limit)
    upper = COMPLETED_AT + timedelta(days=1)
    filters = {
        "completed_from": COMPLETED_AT.isoformat(),
        "completed_to": upper.isoformat(),
        "task_families": ["evidence_qa"],
    }
    async with postgres_session_factory.begin() as db:
        db.add_all([
            candidate("eligible-a"),
            candidate("eligible-b"),
            candidate("excluded", excluded=True),
            candidate("other-family", family="research_stage"),
            candidate("outside-time-range", completed_at=upper),
        ])

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://lens.test",
        cookies={identity.SESSION_COOKIE_NAME: "exporter"},
    ) as client:
        preview = await client.get(f"{EXPORT_API}/preview", params=filters)
        assert preview.status_code == 200
        preview_data = preview.json()["data"]
        assert preview_data["exportable_count"] == 2
        assert sorted(preview_data["split_counts"].values()) == [0, 0, 2]
        assert preview_data["estimated_bytes"] > 0

        async with postgres_session_factory() as db:
            assert await db.scalar(select(func.count()).select_from(SftExportRunORM)) == 0

        newest = await client.get(
            "/api/v1/sft/candidates", params={"sort": "newest", "limit": 1}
        )
        assert newest.json()["data"]["items"][0]["candidate_id"] == "outside-time-range"
        selected = {**filters, "status": "ready", "candidate_ids": ["eligible-b", "excluded"]}
        assert (await client.get(f"{EXPORT_API}/preview", params=selected)).json()[
            "data"
        ]["exportable_count"] == 1
        assert (await client.get(
            f"{EXPORT_API}/preview", params={**selected, "status": "excluded"}
        )).json()["data"]["exportable_count"] == 0
        selection = (await client.post(EXPORT_API, json=selected)).json()["data"]
        selected_download = await client.get(f"{EXPORT_API}/{selection['export_id']}/download")
        with ZipFile(BytesIO(selected_download.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["filters"]["status"] == "ready"
            assert manifest["filters"]["candidate_ids"] == ["eligible-b", "excluded"]
            rows = archive.read("audit/dataset.jsonl").splitlines()
            assert [json.loads(row)["candidate_id"] for row in rows] == ["eligible-b"]
        assert selection["download_expires_at"] is None

        created = (await client.post(EXPORT_API, json=filters)).json()["data"]
        assert (created["status"], created["mode"], created["row_count"]) == ("completed", mode, 2)
        assert created["dataset_contract"] == "sft-v1"
        run_path = f"{EXPORT_API}/{created['export_id']}"
        assert (await client.get(run_path)).json()["data"] == created

        async with postgres_session_factory.begin() as db:
            run = await db.get(SftExportRunORM, created["export_id"])
            assert run.candidate_ids == ["eligible-a", "eligible-b"]
            updated = await db.get(TrainingDataCandidateORM, "eligible-a")
            updated.feedback = [{"comment": "Changed after export"}]

        download = await client.get(f"{run_path}/download")
        assert download.headers["content-type"] == "application/zip"
        assert sha256(download.content).hexdigest() == created["digest"]
        assert (await client.get(f"{run_path}/download")).content == download.content

    with ZipFile(BytesIO(download.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["schema_version"] == "sft-export-2"
        assert manifest["filters"]["task_families"] == ["evidence_qa"]
        assert sorted(manifest["training_row_counts"].values()) == [0, 0, 2]
        for file in manifest["files"]:
            payload = archive.read(file["path"])
            assert (len(payload), sha256(payload).hexdigest()) == (file["bytes"], file["sha256"])

        audit = [json.loads(line) for line in archive.read("audit/dataset.jsonl").splitlines()]
        assert [row["candidate_id"] for row in audit] == ["eligible-a", "eligible-b"]
        assert audit[0]["citations"][0]["source_ref"] == "methods-a"
        assert audit[0]["tools"][0]["arguments"]["api_key"] == "[REDACTED_SECRET]"
        assert audit[0]["feedback"] == [{"comment": "Written by [REDACTED_EMAIL]"}]
        training = archive.read(f"training/{audit[0]['split']}.jsonl").splitlines()
        assert [json.loads(line) for line in training] == [
            {"messages": [
                {"role": "user", "content": QUESTION},
                {"role": "assistant", "content": ANSWER},
            ]}
        ] * 2
        assert json.loads(archive.read("quality-report.json")) == {
            "row_count": 2,
            "excluded_count": 1,
            "issues": [{"code": "invalid_citation", "count": 1}],
            "excluded_candidates": [
                {"candidate_id": "excluded", "reasons": ["invalid_citation"]},
            ],
        }


async def test_export_permission_and_storage_failure(
    postgres_session_factory, object_store, monkeypatch
):
    monkeypatch.setattr(identity, "Client", ExportIdentity())

    def fail_write(*args):
        raise OSError("fixture storage unavailable")

    monkeypatch.setattr(object_store, "write", fail_write)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://lens.test") as client:
        client.cookies.set(identity.SESSION_COOKIE_NAME, "reader")
        denied = await client.get(f"{EXPORT_API}/preview")
        assert denied.status_code == 403
        assert denied.json()["data"]["code"] == "permission_denied"

        client.cookies.set(identity.SESSION_COOKIE_NAME, "exporter")
        invalid = await client.get(
            f"{EXPORT_API}/preview",
            params={"completed_from": "2026-12-06", "completed_to": "2026-12-05T00:00:00Z"},
        )
        assert invalid.json()["data"]["code"] == "invalid_time_range"

        created = (await client.post(EXPORT_API, json={})).json()["data"]
        assert (created["status"], created["error"], created["digest"]) == ("failed", "export_failed", None)
        run_path = f"{EXPORT_API}/{created['export_id']}"
        assert (await client.get(run_path)).json()["data"] == created
        assert (await client.get(f"{run_path}/download")).json()["data"] == {"code": "export_failed"}
