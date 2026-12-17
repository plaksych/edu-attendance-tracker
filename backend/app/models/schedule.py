import enum
from datetime import date, datetime, time
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.catalog import Classroom

from sqlalchemy import (
    CheckConstraint,
    Column,
    Table,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Index,
    SmallInteger,
    String,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class SessionStatus(str, enum.Enum):
    scheduled = "scheduled"
    in_progress = "in_progress"
    finished = "finished"
    cancelled = "cancelled"


class WeekType(str, enum.Enum):
    """Чередование недель: пара идёт каждую неделю, только по белым или только по зелёным."""

    every = "every"
    white = "white"
    green = "green"


schedule_extra_rooms = Table(
    "schedule_extra_rooms",
    Base.metadata,
    Column(
        "schedule_id", ForeignKey("schedule.id", ondelete="CASCADE"), primary_key=True
    ),
    Column(
        "classroom_id",
        ForeignKey("classrooms.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
)


class Schedule(Base):
    __tablename__ = "schedule"

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # Преподаватель и аудитория могут отсутствовать в исходном расписании
    # (иностранный язык, физкультура и т.п.)
    teacher_id: Mapped[int | None] = mapped_column(
        ForeignKey("teachers.id", ondelete="CASCADE"), nullable=True
    )
    discipline_id: Mapped[int] = mapped_column(
        ForeignKey("disciplines.id", ondelete="CASCADE")
    )
    classroom_id: Mapped[int | None] = mapped_column(
        ForeignKey("classrooms.id", ondelete="CASCADE"), nullable=True
    )
    # День недели по ISO: 1 — понедельник, 7 — воскресенье
    weekday: Mapped[int] = mapped_column(SmallInteger)
    starts_at: Mapped[time] = mapped_column(Time)
    ends_at: Mapped[time] = mapped_column(Time)
    week_type: Mapped[WeekType] = mapped_column(
        Enum(WeekType, name="week_type"), default=WeekType.every
    )
    on_date: Mapped[date | None] = mapped_column(Date, index=True)
    week_phase: Mapped[int | None] = mapped_column(SmallInteger)
    source_key: Mapped[str | None] = mapped_column(String(64))
    # Вид занятия из расписания: лек. / пр. / лаб.
    lesson_type: Mapped[str | None] = mapped_column(String(20))

    __table_args__ = (
        Index(
            "uq_schedule_group_slot",
            "group_id",
            "weekday",
            "starts_at",
            "week_type",
            unique=True,
            postgresql_where=text(
                "source_key IS NULL AND on_date IS NULL AND week_phase IS NULL"
            ),
            sqlite_where=text(
                "source_key IS NULL AND on_date IS NULL AND week_phase IS NULL"
            ),
        ),
        UniqueConstraint("source_key", name="uq_schedule_source_key"),
        CheckConstraint(
            "week_phase IS NULL OR (week_phase BETWEEN 1 AND 4 AND on_date IS NULL)",
            name="ck_schedule_week_phase",
        ),
    )

    group: Mapped["Group"] = relationship(back_populates="schedule_items")  # noqa: F821
    teacher: Mapped[Optional["Teacher"]] = relationship(back_populates="schedule_items")  # noqa: F821
    discipline: Mapped["Discipline"] = relationship(back_populates="schedule_items")  # noqa: F821
    classroom: Mapped[Optional["Classroom"]] = relationship(
        back_populates="schedule_items"
    )  # noqa: F821
    extra_classrooms: Mapped[list["Classroom"]] = relationship(
        secondary=schedule_extra_rooms, order_by="Classroom.number", lazy="selectin"
    )

    @property
    def classrooms(self) -> list["Classroom"]:
        return ([self.classroom] if self.classroom else []) + self.extra_classrooms

    sessions: Mapped[list["Session"]] = relationship(back_populates="schedule")


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    expected_count_snapshot: Mapped[int | None] = mapped_column(Integer)
    aggregation_mode_snapshot: Mapped[str] = mapped_column(String(30), default="single")
    schedule_id: Mapped[int] = mapped_column(
        ForeignKey("schedule.id", ondelete="RESTRICT")
    )
    date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[SessionStatus] = mapped_column(
        Enum(SessionStatus, name="session_status"), default=SessionStatus.scheduled
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("schedule_id", "date", name="uq_sessions_schedule_date"),
    )

    schedule: Mapped["Schedule"] = relationship(back_populates="sessions")
    measurements: Mapped[list["Measurement"]] = relationship(  # noqa: F821
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="Measurement.planned_at",
    )
    attendance: Mapped[Optional["AttendanceRecord"]] = relationship(  # noqa: F821
        back_populates="session", cascade="all, delete-orphan", uselist=False
    )


class UnscheduledLesson(Base):
    __tablename__ = "unscheduled_lessons"

    id: Mapped[int] = mapped_column(primary_key=True)
    group: Mapped[str] = mapped_column(String(50))
    discipline: Mapped[str] = mapped_column(String(300))
    teacher: Mapped[str | None] = mapped_column(String(200))
    classroom: Mapped[str | None] = mapped_column(String(50))
    lesson_type: Mapped[str | None] = mapped_column(String(20))
    starts_at: Mapped[time | None] = mapped_column(Time)
    on_date: Mapped[date | None] = mapped_column(Date)
    weekday: Mapped[int | None] = mapped_column(SmallInteger)
    week_label: Mapped[str | None] = mapped_column(String(60))
    source_row: Mapped[int] = mapped_column(Integer)
    source_key: Mapped[str] = mapped_column(String(64), unique=True)


class CalendarException(Base):
    __tablename__ = "calendar_exceptions"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    teaching: Mapped[bool] = mapped_column(default=False)
    weekday: Mapped[int | None] = mapped_column(SmallInteger)
    week_type: Mapped[str | None] = mapped_column(String(10))
    reason: Mapped[str] = mapped_column(String(300))
