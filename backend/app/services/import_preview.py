"""Parse first, recheck conflicts under a database lock, then commit atomically."""

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json

from openpyxl import load_workbook
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import joinedload

from app.core.classrooms import (
    classroom_numbers,
    excluded_classroom,
    normalize_classroom,
)
from app.core.config import settings
from app.models import (
    Classroom,
    Discipline,
    Group,
    Schedule,
    Teacher,
    UnscheduledLesson,
    WeekType,
)
from app.schemas.schedule import UnscheduledLessonData
from app.services import legacy_workbook, schedule_import, timetable_import
from app.services.file_validation import validate_workbook
from app.services.weeks import week_phase_for_date, week_type_for_date


class Lesson(BaseModel):
    group: str = Field(min_length=1, max_length=50)
    discipline: str = Field(min_length=1, max_length=300)
    teacher: str | None = Field(default=None, max_length=200)
    classroom: str | None = Field(default=None, max_length=50)
    weekday: int = Field(ge=1, le=7)
    starts_at: time
    ends_at: time
    week_type: WeekType = WeekType.every
    lesson_type: str | None = Field(default=None, max_length=20)
    on_date: date | None = None
    week_phase: int | None = Field(default=None, ge=1, le=4)

    _normalize_room = field_validator("classroom")(normalize_classroom)

    @model_validator(mode="after")
    def valid_times(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("Окончание должно быть позже начала")
        return self


class UnscheduledRow(UnscheduledLessonData):
    source_key: str = Field(min_length=64, max_length=64)


@dataclass
class ParsedImport:
    lessons: list[Lesson]
    errors: list[str] = field(default_factory=list)
    source_rows: list[int] | None = None
    excluded: dict[str, list[int]] = field(default_factory=dict)
    unscheduled: list[UnscheduledRow] = field(default_factory=list)


EXPORT_HEADERS = {
    **{
        label: key
        for label, key in schedule_import.EXPECTED_HEADERS.items()
        if key not in {"starts_at", "ends_at"}
    },
    "время занятий": "time_range",
    "цвет недели": "week_type",
    "дата": "date",
    "вид занятия": "lesson_type",
}
WEEK_PHASES = {
    "белая нечетная": (WeekType.white, 1),
    "зеленая нечетная": (WeekType.green, 2),
    "белая четная": (WeekType.white, 3),
    "зеленая четная": (WeekType.green, 4),
}


def parse(stream, *, suffix: str = ".xlsx"):
    if suffix == ".xls":
        wb = legacy_workbook.load_xls(stream)
        try:
            if timetable_import.has_timetable_header(wb.worksheets[0]):
                lessons, errors = timetable_import.parse_sheets(wb.worksheets)
                return ParsedImport(
                    [Lesson.model_validate(asdict(lesson)) for lesson in lessons],
                    errors,
                )
            return _parse_rows(wb.active.iter_rows(values_only=True))
        finally:
            wb.close()

    validate_workbook(stream)
    if timetable_import.looks_like_timetable(stream):
        stream.seek(0)
        lessons, errors = timetable_import.parse_workbook(stream)
        return ParsedImport(
            [Lesson.model_validate(asdict(lesson)) for lesson in lessons], errors
        )
    stream.seek(0)
    wb = load_workbook(stream, read_only=True, data_only=False)
    try:
        return _parse_rows(wb.active.iter_rows(values_only=True))
    finally:
        wb.close()


def _parse_rows(rows):
    header = next(rows, [])
    allowed_export_headers = {**EXPORT_HEADERS, "время": "starts_at"}
    export_columns = {
        allowed_export_headers[title]: index
        for index, cell in enumerate(header)
        if (title := str(cell).strip().lower()) in allowed_export_headers
    }
    if set(EXPORT_HEADERS.values()) <= export_columns.keys():
        return _parse_export(rows, export_columns)

    columns = schedule_import._map_headers(header)
    lessons, errors = [], []
    excluded = defaultdict(list)
    for number, row in enumerate(rows, 2):
        if not any(v is not None for v in row):
            continue
        try:
            values = {key: row[index] for key, index in columns.items()}
            for key in ("group", "teacher", "discipline", "classroom"):
                values[key] = (
                    str(values[key]).strip() if values.get(key) is not None else None
                )
            if excluded_classroom(values["classroom"]):
                excluded["Исключённые аудитории"].append(number)
                continue
            values["weekday"] = schedule_import._parse_weekday(values["weekday"])
            values["starts_at"] = schedule_import._parse_time(values["starts_at"])
            values["ends_at"] = schedule_import._parse_time(values["ends_at"])
            week = str(values.get("week_type") or "").strip().lower()
            if week not in schedule_import.WEEK_TYPES:
                raise ValueError("Неизвестный тип недели")
            values["week_type"] = schedule_import.WEEK_TYPES[week]
            lessons.append(Lesson.model_validate(values))
        except (ValueError, TypeError, IndexError) as exc:
            errors.append(
                f"Строка {number}: некорректное значение ({type(exc).__name__})"
            )
    return ParsedImport(lessons, errors, excluded=dict(excluded))


def _export_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value and str(value).strip():
        return date.fromisoformat(str(value).strip().split()[0])
    return None


def _export_time_range(span, start):
    if span and str(span).strip():
        times = timetable_import.parse_time_range(str(span))
        if times is None:
            raise ValueError("Не удалось распознать время пары")
        return times
    if start and str(start).strip():
        starts_at = schedule_import._parse_time(start)
        ends_at = (datetime.combine(date.min, starts_at) + timedelta(minutes=90)).time()
        return starts_at, ends_at
    return None


def _parse_export(rows, columns):
    lessons, source_rows, unscheduled = [], [], []
    excluded = defaultdict(list)
    export_weeks = {
        **schedule_import.WEEK_TYPES,
        "всегда": WeekType.every,
    }
    for number, row in enumerate(rows, 2):
        if not any(value is not None for value in row):
            continue
        values = {
            key: row[index] if index < len(row) else None
            for key, index in columns.items()
        }
        try:
            details = {
                key: (str(values[key]).strip() or None)
                if values[key] is not None
                else None
                for key in (
                    "group",
                    "discipline",
                    "teacher",
                    "classroom",
                    "lesson_type",
                )
            }
            if excluded_classroom(details["classroom"]):
                excluded["Исключённые аудитории"].append(number)
                continue
            details["classroom"] = normalize_classroom(details["classroom"])
            on_date = _export_date(values["date"])
            weekday = (
                on_date.isoweekday()
                if on_date is not None
                else schedule_import._parse_weekday(values["weekday"])
                if values["weekday"]
                else None
            )
            try:
                times = _export_time_range(
                    values["time_range"], values.get("starts_at")
                )
            except ValueError:
                times = None
            week_label = str(values["week_type"] or "").strip()
            if times is None or weekday is None:
                source_key = sha256(
                    json.dumps(row, ensure_ascii=True, default=str).encode()
                ).hexdigest()
                unscheduled.append(
                    UnscheduledRow(
                        **details,
                        starts_at=times[0] if times else None,
                        on_date=on_date,
                        weekday=weekday,
                        week_label=week_label or None,
                        source_row=number,
                        source_key=source_key,
                    )
                )
                continue
            week = week_label.lower().replace("ё", "е")
            if on_date is not None:
                week_type, phase = WeekType.every, None
            else:
                if week in WEEK_PHASES:
                    week_type, phase = WEEK_PHASES[week]
                elif week and week in export_weeks:
                    week_type, phase = export_weeks[week], None
                else:
                    excluded["Строки с неподдерживаемым правилом недели"].append(number)
                    continue
            lessons.append(
                Lesson(
                    **details,
                    weekday=weekday,
                    starts_at=times[0],
                    ends_at=times[1],
                    week_type=week_type,
                    on_date=on_date,
                    week_phase=phase,
                )
            )
            source_rows.append(number)
        except (ValueError, TypeError):
            excluded["Некорректные данные занятия"].append(number)
    return ParsedImport(
        lessons,
        source_rows=source_rows,
        excluded=dict(excluded),
        unscheduled=unscheduled,
    )


def as_lesson(item):
    return Lesson(
        group=item.group.name,
        discipline=item.discipline.name,
        teacher=item.teacher.full_name if item.teacher else None,
        classroom=",".join(room.number for room in item.classrooms) or None,
        weekday=item.weekday,
        starts_at=item.starts_at,
        ends_at=item.ends_at,
        week_type=item.week_type,
        lesson_type=item.lesson_type,
        on_date=item.on_date,
        week_phase=item.week_phase,
    )


def _is_shared_lesson(lesson: Lesson, other: Lesson) -> bool:
    if lesson.group == other.group:
        return False
    if (lesson.starts_at, lesson.ends_at, lesson.discipline, lesson.lesson_type) != (
        other.starts_at,
        other.ends_at,
        other.discipline,
        other.lesson_type,
    ):
        return False
    resources = (
        (lesson.teacher, other.teacher),
        (
            set(classroom_numbers(lesson.classroom)),
            set(classroom_numbers(other.classroom)),
        ),
    )
    return any(left and left == right for left, right in resources) and all(
        not left or not right or left == right for left, right in resources
    )


def _same_calendar_slot(lesson: Lesson, other: Lesson) -> bool:
    if lesson.on_date is not None and other.on_date is not None:
        return lesson.on_date == other.on_date
    if lesson.on_date is not None or other.on_date is not None:
        dated, recurring = (
            (lesson, other) if lesson.on_date is not None else (other, lesson)
        )
        day = dated.on_date
        if day < settings.semester_start or (
            settings.semester_end and day > settings.semester_end
        ):
            return False
        return recurring.week_type in (WeekType.every, week_type_for_date(day)) and (
            recurring.week_phase is None
            or recurring.week_phase == week_phase_for_date(day)
        )
    return (
        lesson.week_type == other.week_type
        or WeekType.every in (lesson.week_type, other.week_type)
    ) and (
        lesson.week_phase is None
        or other.week_phase is None
        or lesson.week_phase == other.week_phase
    )


class _ScheduleIndex:
    def __init__(self, lessons=()):
        self.lessons = []
        self.signatures = set()
        self.resources = defaultdict(list)
        for lesson in lessons:
            self.add(lesson)

    @staticmethod
    def keys(lesson):
        return (
            (lesson.weekday, label, name)
            for label, name in (
                ("группа", lesson.group),
                ("преподаватель", lesson.teacher),
                *(
                    ("аудитория", number)
                    for number in classroom_numbers(lesson.classroom)
                ),
            )
            if name
        )

    @staticmethod
    def signature(lesson):
        return tuple(
            (
                key,
                tuple(sorted(classroom_numbers(value)))
                if key == "classroom"
                else value,
            )
            for key, value in lesson
        )

    def __contains__(self, lesson):
        return self.signature(lesson) in self.signatures

    def add(self, lesson):
        for key in self.keys(lesson):
            self.resources[key].append(len(self.lessons))
        self.lessons.append(lesson)
        self.signatures.add(self.signature(lesson))

    def overlaps(self, lesson):
        matches = defaultdict(list)
        for key in self.keys(lesson):
            for index in self.resources.get(key, ()):
                other = self.lessons[index]
                if (
                    lesson.starts_at < other.ends_at
                    and other.starts_at < lesson.ends_at
                    and _same_calendar_slot(lesson, other)
                    and not _is_shared_lesson(lesson, other)
                ):
                    matches[index].append(key[1])
        return matches


def _existing_schedule(db, exclude_schedule_id=None):
    query = (
        select(Schedule)
        .options(
            joinedload(Schedule.group),
            joinedload(Schedule.discipline),
            joinedload(Schedule.teacher),
            joinedload(Schedule.classroom),
        )
        .order_by(Schedule.id)
    )
    if exclude_schedule_id is not None:
        query = query.where(Schedule.id != exclude_schedule_id)
    return _ScheduleIndex(as_lesson(item) for item in db.scalars(query))


def conflicts(db, lessons, *, exclude_schedule_id=None):
    known = _existing_schedule(db, exclude_schedule_id)
    errors, accepted, skipped = [], [], 0
    for index, item in enumerate(lessons, 1):
        if item in known:
            skipped += 1
            continue
        for _, reasons in sorted(known.overlaps(item).items()):
            errors.append(f"Запись {index}: пересечение по полям {', '.join(reasons)}")
        known.add(item)
        accepted.append(item)
    return accepted, skipped, errors


def select_export_lessons(db, parsed: ParsedImport):
    existing = _existing_schedule(db)
    incoming = _ScheduleIndex()
    accepted = []
    accepted_rows = []
    overlapping_rows = set()
    excluded = defaultdict(list, parsed.excluded)

    for row, lesson in zip(parsed.source_rows or (), parsed.lessons, strict=True):
        if lesson in existing or lesson in incoming:
            excluded["Дубликаты"].append(row)
        else:
            if existing.overlaps(lesson):
                overlapping_rows.add(row)
            for index in incoming.overlaps(lesson):
                overlapping_rows.update((accepted_rows[index], row))
            incoming.add(lesson)
            accepted.append(lesson)
            accepted_rows.append(row)

    unscheduled, repeats = select_unscheduled(db, parsed.unscheduled)
    if repeats:
        excluded["Дубликаты"].extend(repeats)
    return accepted, unscheduled, dict(excluded), sorted(overlapping_rows)


def select_unscheduled(db, entries):
    seen = set(db.scalars(select(UnscheduledLesson.source_key)))
    accepted, skipped = [], []
    for entry in entries:
        if entry.source_key in seen:
            skipped.append(entry.source_row)
        else:
            seen.add(entry.source_key)
            accepted.append(entry)
    return accepted, skipped


def new_export_lessons(db, lessons):
    known = _existing_schedule(db)
    accepted = []
    for lesson in lessons:
        if lesson not in known:
            known.add(lesson)
            accepted.append(lesson)
    return accepted


def lock_schedule(db):
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(78230412)"))


def apply(db, lessons, *, from_export=False):
    created = 0
    cache = {}

    def get(model, field_name, name):
        if not name:
            return None
        key = (model, name)
        if key not in cache:
            cache[key] = schedule_import._get_or_create(db, model, {field_name: name})
        return cache[key]

    for lesson in lessons:
        group = get(Group, "name", lesson.group)
        discipline = get(Discipline, "name", lesson.discipline)
        teacher = get(Teacher, "full_name", lesson.teacher)
        rooms = [
            get(Classroom, "number", number)
            for number in classroom_numbers(lesson.classroom)
        ]
        db.add(
            Schedule(
                group_id=group.id,
                discipline_id=discipline.id,
                teacher_id=teacher.id if teacher else None,
                classroom=rooms[0] if rooms else None,
                extra_classrooms=rooms[1:],
                weekday=lesson.weekday,
                starts_at=lesson.starts_at,
                ends_at=lesson.ends_at,
                week_type=lesson.week_type,
                lesson_type=lesson.lesson_type,
                on_date=lesson.on_date,
                week_phase=lesson.week_phase,
                source_key=(
                    sha256(lesson.model_dump_json().encode()).hexdigest()
                    if from_export
                    else None
                ),
            )
        )
        created += 1
    db.flush()
    return created
