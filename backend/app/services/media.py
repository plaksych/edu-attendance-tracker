"""Временные ссылки на медиа в MinIO.

Frontend не имеет прямого доступа к бакету: backend подписывает URL
с ограниченным сроком действия. После истечения срока хранения ссылки
не выдаются — файлы удалены lifecycle-политикой.
"""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import HTTPException, status
from sqlalchemy.orm import Session as DbSession, joinedload
from sqlalchemy import select
from minio.error import S3Error

from app.core.config import settings
from app.core.object_storage import get_client, get_presign_client
from app.core.security import utc
from app.models import CameraCapture, RecognitionJob

EXPIRED_REASON = "медиа удалено по сроку хранения"


def _presign(bucket: str, key: str) -> str:
    client = get_client() if settings.minio_gateway_proxy else get_presign_client()
    signed = client.presigned_get_object(
        bucket,
        key,
        expires=timedelta(seconds=settings.presign_expiry_seconds),
    )
    if settings.minio_gateway_proxy:
        parts = urlsplit(signed)
        return f"/_media{parts.path}?{parts.query}"
    return signed


def checked_link(bucket: str, key: str):
    try:
        get_client().stat_object(bucket, key)
    except S3Error as exc:
        if exc.code in {"NoSuchKey", "NoSuchObject", "NoSuchBucket"}:
            return None, "Файл отсутствует в хранилище"
        raise HTTPException(503, "Хранилище временно недоступно") from None
    except Exception:
        raise HTTPException(503, "Хранилище временно недоступно") from None
    return _presign(bucket, key), None


def capture_media_links(db: DbSession, capture_id: int) -> dict:
    capture = (
        db.scalars(
            select(CameraCapture)
            .where(CameraCapture.id == capture_id)
            .options(
                joinedload(CameraCapture.recognition_job).joinedload(
                    RecognitionJob.result
                )
            )
        )
        .unique()
        .one_or_none()
    )
    if capture is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Запись не найдена")

    now = datetime.now(timezone.utc)
    video_url = None
    video_reason = None
    if capture.original_object_key and capture.original_bucket:
        uploaded_at = capture.capture_finished_at or capture.created_at
        expires_at = utc(uploaded_at) + timedelta(days=settings.original_retention_days)
        if now >= expires_at:
            video_reason = EXPIRED_REASON
        else:
            video_url, video_reason = checked_link(
                capture.original_bucket, capture.original_object_key
            )
    else:
        video_reason = "видео не записано"

    annotated_url = None
    annotated_reason = None
    result = capture.recognition_job.result if capture.recognition_job else None
    if result is None:
        annotated_reason = "кадр ещё не сформирован"
    elif result.media_expires_at is not None and now >= utc(result.media_expires_at):
        annotated_reason = EXPIRED_REASON
    else:
        annotated_url, annotated_reason = checked_link(
            result.annotated_bucket, result.annotated_object_key
        )

    return {
        "video_url": video_url,
        "video_unavailable_reason": video_reason,
        "annotated_url": annotated_url,
        "annotated_unavailable_reason": annotated_reason,
        "expires_in_seconds": settings.presign_expiry_seconds,
    }
