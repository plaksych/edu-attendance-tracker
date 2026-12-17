from sqlalchemy import Boolean, false, Enum, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.classrooms import default_lecture_hall
from app.core.database import Base
from app.models.enums import CameraAggregationMode


class Group(Base):
    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50), unique=True)
    course: Mapped[int] = mapped_column(Integer, default=1)
    faculty: Mapped[str | None] = mapped_column(String(200))
    # Численность группы; используется как expected_count при расчёте посещаемости
    students_count: Mapped[int] = mapped_column(Integer, default=0)

    schedule_items: Mapped[list["Schedule"]] = relationship(back_populates="group")  # noqa: F821


class Teacher(Base):
    __tablename__ = "teachers"

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(200), index=True)
    email: Mapped[str | None] = mapped_column(String(200))
    department: Mapped[str | None] = mapped_column(String(200))

    __table_args__ = (UniqueConstraint("full_name", name="uq_teachers_full_name"),)

    schedule_items: Mapped[list["Schedule"]] = relationship(back_populates="teacher")  # noqa: F821


class Discipline(Base):
    __tablename__ = "disciplines"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300), unique=True)

    schedule_items: Mapped[list["Schedule"]] = relationship(back_populates="discipline")  # noqa: F821


class Classroom(Base):
    __tablename__ = "classrooms"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(50), unique=True)
    lecture_hall: Mapped[bool] = mapped_column(
        Boolean,
        server_default=false(),
        default=lambda context: default_lecture_hall(
            context.get_current_parameters()["number"]
        ),
    )
    capacity: Mapped[int | None] = mapped_column(Integer)
    aggregation_mode: Mapped[CameraAggregationMode] = mapped_column(
        Enum(CameraAggregationMode, name="camera_aggregation_mode"),
        default=CameraAggregationMode.single,
    )

    schedule_items: Mapped[list["Schedule"]] = relationship(back_populates="classroom")  # noqa: F821
    camera_links: Mapped[list["ClassroomCamera"]] = relationship(  # noqa: F821
        back_populates="classroom",
        cascade="all, delete-orphan",
        order_by="ClassroomCamera.priority",
    )
