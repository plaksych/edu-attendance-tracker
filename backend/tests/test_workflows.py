from datetime import date
from gzip import decompress
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook
from PIL import Image
import pytest
from sqlalchemy import select

from test_access import login
from app.models import (
    RecognitionJob,
    RecognitionStatus,
    RecognitionResult,
    RecognitionUpload,
    Schedule,
    Session,
)
from app.core.config import settings
from app.services.file_validation import validate_workbook
from app.services.sessions import ensure_sessions_for_date


# Synthetic Excel 97 workbooks generated with xlwt.
FIXTURES = Path(__file__).with_name("fixtures")


def png():
    buffer = BytesIO()
    Image.new("RGB", (24, 24), "white").save(buffer, "PNG")
    return buffer.getvalue()


def test_evaluation_uses_latest_job_per_scoped_material(world):
    client, factory = world
    with factory() as db:
        for upload in db.scalars(select(RecognitionUpload)).all():
            upload.reference_people_count = 10
            for count in (8, 9):
                job = RecognitionJob(
                    upload_id=upload.id, status=RecognitionStatus.completed
                )
                job.result = RecognitionResult(
                    people_count=count,
                    detected_median=count,
                    detected_percentile_75=count,
                    detected_max=count,
                    sampled_frames=1,
                    representative_frame_ms=0,
                    absolute_error=10 - count,
                    relative_error=(10 - count) / 10,
                    within_tolerance=count == 9,
                    annotated_bucket="private",
                    annotated_object_key=f"{upload.id}/{count}.jpg",
                )
                db.add(job)
        db.commit()
    login(client, "teacher")
    summary = client.get("/api/v1/recognition/evaluation/summary")
    assert summary.status_code == 200, summary.text
    assert summary.json()["checked_materials"] == 1
    assert summary.json()["mean_absolute_error"] == 1
    with factory() as db:
        db.add(RecognitionJob(upload_id=1))
        db.commit()
    assert (
        client.get("/api/v1/recognition/evaluation/summary").json()["checked_materials"]
        == 0
    )


def test_cancel_session_revokes_upload_claim_and_blocks_new_work(world):
    client, factory = world
    with factory() as db:
        job = db.scalar(select(RecognitionJob).where(RecognitionJob.upload_id == 1))
        job.status = RecognitionStatus.processing
        job.claim_token = "00000000-0000-0000-0000-000000000001"
        db.commit()
    headers = login(client, "operator")
    response = client.post("/api/v1/sessions/1/cancel", headers=headers)
    assert response.status_code == 200, response.text
    with factory() as db:
        job = db.scalar(select(RecognitionJob).where(RecognitionJob.upload_id == 1))
        assert job.status == RecognitionStatus.cancelled and job.claim_token is None
        other = db.scalar(select(RecognitionJob).where(RecognitionJob.upload_id == 2))
        assert other.status == RecognitionStatus.pending
    retry = client.post(
        "/api/v1/recognition/uploads/1/retry",
        headers={**headers, "Idempotency-Key": "after-cancel"},
    )
    assert retry.status_code == 409
    with patch("app.services.recognition_uploads.store_upload") as store:
        upload = client.post(
            "/api/v1/recognition/uploads",
            headers={**headers, "Idempotency-Key": "cancelled-upload"},
            files={"file": ("unit.png", png(), "image/png")},
            data={"session_id": "1"},
        )
        assert upload.status_code == 409
        store.assert_not_called()


def workbook(rows):
    wb = Workbook()
    wb.active.append(
        [
            "Группа",
            "Преподаватель",
            "Дисциплина",
            "Аудитория",
            "День недели",
            "Начало",
            "Конец",
        ]
    )
    for row in rows:
        wb.active.append(row)
    stream = BytesIO()
    wb.save(stream)
    return stream.getvalue()


def test_upload_idempotency_real_decode_scope_and_retry(world):
    client, factory = world
    headers = {**login(client, "teacher"), "Idempotency-Key": "upload-one"}
    with patch(
        "app.services.recognition_uploads.store_upload",
        return_value=("private", "unit.png"),
    ) as store:
        response = client.post(
            "/api/v1/recognition/uploads",
            headers=headers,
            files={"file": ("unit.png", png(), "image/png")},
            data={"session_id": "1"},
        )
        assert response.status_code == 202, response.text
        identity = response.json()["id"]
        second = client.post(
            "/api/v1/recognition/uploads",
            headers=headers,
            files={"file": ("unit.png", png(), "image/png")},
            data={"session_id": "1"},
        )
        assert second.status_code == 202 and second.json()["id"] == identity
        assert store.call_count == 1
        changed = client.post(
            "/api/v1/recognition/uploads",
            headers=headers,
            files={"file": ("different.png", png(), "image/png")},
        )
        assert changed.status_code == 409
        forbidden = client.post(
            "/api/v1/recognition/uploads",
            headers=headers,
            files={"file": ("unit.png", png(), "image/png")},
            data={"session_id": "2"},
        )
        assert forbidden.status_code == 404
    with factory() as db:
        job = db.scalar(
            select(RecognitionJob).where(RecognitionJob.upload_id == identity)
        )
        old_id = job.id
        job.status = RecognitionStatus.failed
        db.commit()
    retry_headers = {**headers, "Idempotency-Key": "retry-one"}
    first = client.post(
        f"/api/v1/recognition/uploads/{identity}/retry", headers=retry_headers
    )
    assert first.status_code == 202, first.text
    assert first.json()["job"]["id"] != old_id
    second = client.post(
        f"/api/v1/recognition/uploads/{identity}/retry", headers=retry_headers
    )
    assert second.status_code == 202, second.text
    history = client.get(f"/api/v1/recognition/uploads/{identity}/history").json()
    assert len(history["jobs"]) == 2
    assert history["jobs"][0]["status"] == "failed"


@pytest.mark.parametrize("extension", ("xls", "xlsx"))
def test_preview_no_writes_confirm_atomic_replay(world, extension):
    client, factory = world
    headers = login(client, "operator")
    data = (
        (FIXTURES / "schedule-flat.xls.fixture").read_bytes()
        if extension == "xls"
        else workbook([["NEW", "Teacher", "Math", "301", 1, "09:00", "10:30"]])
    )
    response = client.post(
        "/api/v1/schedule/import/preview",
        headers=headers,
        files={"file": (f"schedule.{extension.upper()}", data)},
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["created"] == 1 and not preview["errors"]
    assert preview["rows"][0]["classroom"] == "301"
    assert preview["rows"][0]["starts_at"] == "09:00:00"
    with factory() as db:
        assert len(db.scalars(select(Schedule)).all()) == 2
    route = f"/api/v1/schedule/import/{preview['preview_id']}/confirm"
    assert client.post(route, headers=headers).json()["created"] == 1
    assert client.post(route, headers=headers).json()["created"] == 0
    with factory() as db:
        assert len(db.scalars(select(Schedule)).all()) == 3


def test_xls_preview_preserves_merged_week_slots(world):
    client, _ = world
    response = client.post(
        "/api/v1/schedule/import/preview",
        headers=login(client, "operator"),
        files={
            "file": ("grid.xls", (FIXTURES / "schedule-grid.xls.fixture").read_bytes())
        },
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["created"] == 3 and not preview["errors"]
    assert [
        (row["week_type"], row["classroom"], row["starts_at"])
        for row in preview["rows"]
    ] == [
        ("every", "301", "09:00:00"),
        ("white", "302", "09:00:00"),
        ("green", "303", "09:00:00"),
    ]


def test_xls_preview_rejects_non_excel_data(world):
    client, _ = world
    response = client.post(
        "/api/v1/schedule/import/preview",
        headers=login(client, "operator"),
        files={"file": ("invalid.xls", b"invalid Excel file")},
    )
    assert response.status_code == 422, response.text


def test_large_semester_export_keeps_all_timing_modes_and_skips_reuploads(
    world, monkeypatch
):
    client, factory = world
    headers = login(client, "operator")
    data = decompress((FIXTURES / "schedule-export.xls.fixture.gz").read_bytes())
    response = client.post(
        "/api/v1/schedule/import/preview",
        headers=headers,
        files={"file": ("semester.xls", data)},
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["created"] == 11
    assert preview["skipped"] == 1
    assert preview["unscheduled"] == 2
    assert preview["errors"] == []
    assert {"NEW-SHARED-A", "NEW-SHARED-B"} <= {row["group"] for row in preview["rows"]}
    assert (
        next(row for row in preview["rows"] if row["group"] == "NEW-WEEK")["week_phase"]
        == 1
    )
    dated = [row for row in preview["rows"] if row["group"] == "NEW-DATE"]
    assert [row["on_date"] for row in dated] == [
        "2025-11-10",
        "2025-11-17",
        "2025-11-17",
    ]
    assert all(row["ends_at"] == "10:30:00" for row in dated)
    assert preview["excluded"] == {"Дубликаты": [8]}
    assert preview["overlapping_rows"] == [6, 7, 11, 12, 13, 14]
    with factory() as db:
        assert len(db.scalars(select(Schedule)).all()) == 2
    route = f"/api/v1/schedule/import/{preview['preview_id']}/confirm"
    response = client.post(route, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "created": 11,
        "skipped": 1,
        "unscheduled": 2,
        "errors": [],
    }
    pending = client.get("/api/v1/schedule/unscheduled").json()
    assert {row["source_row"] for row in pending} == {5, 13640}
    repeated = client.post(
        "/api/v1/schedule/import/preview",
        headers=headers,
        files={"file": ("semester.xls", data)},
    ).json()
    assert repeated["created"] == repeated["unscheduled"] == 0
    assert repeated["skipped"] == 14
    replay = client.post(
        f"/api/v1/schedule/import/{repeated['preview_id']}/confirm", headers=headers
    )
    assert replay.json() == {"created": 0, "skipped": 14, "errors": []}
    monkeypatch.setattr(settings, "semester_start", date(2026, 9, 21))
    monkeypatch.setattr(settings, "semester_end", date(2026, 10, 25))
    with factory() as db:
        assert len(db.scalars(select(Schedule)).all()) == 13
        phase_row = next(
            item
            for item in db.scalars(select(Schedule))
            if item.group.name == "NEW-WEEK"
        )
        for day in (date(2025, 11, 17), date(2026, 9, 23), date(2026, 10, 7)):
            ensure_sessions_for_date(db, day)
            ensure_sessions_for_date(db, day)
        assert (
            len(
                db.scalars(
                    select(Session).where(Session.date == date(2025, 11, 17))
                ).all()
            )
            == 2
        )
        assert db.scalars(
            select(Session.date).where(Session.schedule_id == phase_row.id)
        ).all() == [date(2026, 9, 23)]


def test_import_errors_never_partially_commit(world):
    client, factory = world
    headers = login(client, "operator")
    data = workbook(
        [
            ["NEW", "T", "D", "R", 1, "09:00", "10:30"],
            ["NEW", "T", "D", "R", 1, "10:00", "11:30"],
        ]
    )
    preview = client.post(
        "/api/v1/schedule/import/preview",
        headers=headers,
        files={"file": ("schedule.xlsx", data)},
    ).json()
    assert preview["errors"]
    assert (
        client.post(
            f"/api/v1/schedule/import/{preview['preview_id']}/confirm", headers=headers
        ).status_code
        == 409
    )
    with factory() as db:
        assert len(db.scalars(select(Schedule)).all()) == 2


def test_formula_workbook_is_rejected():
    with pytest.raises(ValueError):
        validate_workbook(
            BytesIO(workbook([["=2+2", "T", "D", "R", 1, "9:00", "10:00"]]))
        )
