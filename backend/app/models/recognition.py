from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    false,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    JSON,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.core.config import settings
from app.core.database import Base
from app.models.enums import RecognitionMediaType, RecognitionStatus


class RecognitionUpload(Base):
    """Входной файл для распознавания без камеры и расписания."""

    __tablename__ = "recognition_uploads"
    __table_args__ = (UniqueConstraint("measurement_id", name="uq_upload_measurement"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    session_id: Mapped[int | None] = mapped_column(
        ForeignKey("sessions.id", ondelete="RESTRICT"), index=True
    )
    measurement_id: Mapped[int | None] = mapped_column(
        ForeignKey("measurements.id", ondelete="RESTRICT")
    )
    recorded_classroom_id: Mapped[int | None] = mapped_column(
        ForeignKey("classrooms.id", ondelete="RESTRICT")
    )
    recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    filename: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[RecognitionMediaType] = mapped_column(
        Enum(RecognitionMediaType, name="recognition_media_type")
    )
    original_bucket: Mapped[str] = mapped_column(String(100))
    original_object_key: Mapped[str] = mapped_column(String(700), unique=True)
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    label: Mapped[str | None] = mapped_column(String(160))
    reference_people_count: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    jobs: Mapped[list["RecognitionJob"]] = relationship(
        back_populates="upload",
        cascade="all, delete-orphan",
        order_by="RecognitionJob.id",
    )

    @property
    def job(self):
        return self.jobs[-1] if self.jobs else None


class RecognitionJob(Base):
    """Задание распознавания записи камеры или загруженного файла."""

    __tablename__ = "recognition_jobs"
    lecture_hall: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    camera_capture_id: Mapped[int | None] = mapped_column(
        ForeignKey("camera_captures.id", ondelete="CASCADE"), unique=True, nullable=True
    )
    upload_id: Mapped[int | None] = mapped_column(
        ForeignKey("recognition_uploads.id", ondelete="CASCADE"), nullable=True
    )
    status: Mapped[RecognitionStatus] = mapped_column(
        Enum(RecognitionStatus, name="recognition_status"),
        default=RecognitionStatus.pending,
    )
    worker_id: Mapped[str | None] = mapped_column(String(100))
    claim_token: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0)
    model_name: Mapped[str] = mapped_column(String(100), default="yolov8n")
    model_version: Mapped[str] = mapped_column(String(100), default="8")
    sample_rate_fps: Mapped[float] = mapped_column(Float, default=1.0)
    confidence_threshold: Mapped[float] = mapped_column(
        Float, default=lambda: settings.recognition_confidence_threshold
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "(camera_capture_id IS NOT NULL AND upload_id IS NULL) "
            "OR (camera_capture_id IS NULL AND upload_id IS NOT NULL)",
            name="ck_recognition_jobs_single_source",
        ),
    )

    camera_capture: Mapped["CameraCapture | None"] = relationship(  # noqa: F821
        back_populates="recognition_job"
    )
    upload: Mapped["RecognitionUpload | None"] = relationship(back_populates="jobs")
    result: Mapped["RecognitionResult | None"] = relationship(
        back_populates="job", uselist=False
    )


class RecognitionResult(Base):
    """Итог обработки одного ролика: агрегаты по кадрам и ключ размеченного кадра."""

    __tablename__ = "recognition_results"

    id: Mapped[int] = mapped_column(primary_key=True)
    recognition_job_id: Mapped[int] = mapped_column(
        ForeignKey("recognition_jobs.id", ondelete="CASCADE"), unique=True
    )
    people_count: Mapped[int] = mapped_column(Integer)
    inference_metadata: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql")
    )
    detected_median: Mapped[float] = mapped_column(Float)
    detected_percentile_75: Mapped[float] = mapped_column(Float)
    detected_max: Mapped[int] = mapped_column(Integer)
    average_confidence: Mapped[float | None] = mapped_column(Float)
    count_stddev: Mapped[float] = mapped_column(Float, default=0.0)
    sampled_frames: Mapped[int] = mapped_column(Integer)
    source_frames: Mapped[int] = mapped_column(Integer, default=1)
    source_duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    representative_frame_ms: Mapped[int] = mapped_column(Integer)
    absolute_error: Mapped[int | None] = mapped_column(Integer)
    relative_error: Mapped[float | None] = mapped_column(Float)
    within_tolerance: Mapped[bool | None] = mapped_column()
    annotated_bucket: Mapped[str] = mapped_column(String(100))
    annotated_object_key: Mapped[str] = mapped_column(String(700))
    media_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    job: Mapped[RecognitionJob] = relationship(back_populates="result")
