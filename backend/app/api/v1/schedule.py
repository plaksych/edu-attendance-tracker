from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import PurePath
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession, joinedload
from pydantic import BaseModel, Field

from app.core.classrooms import excluded_classroom
from app.core.database import get_db
from app.models import CalendarException, Schedule, Session, UnscheduledLesson
from app.schemas.schedule import (
    ScheduleCreate,
    ScheduleImportResult,
    ScheduleRead,
    UnscheduledLessonRead,
    WeekTypeRead,
)
from app.services import schedule_import
from app.services import import_preview
from app.models.requests import ImportPreview
from app.core.security import utc
from app.services.weeks import current_local_date, week_type_for_date

router = APIRouter(prefix="/schedule", tags=["Расписание"])

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class CalendarInput(BaseModel):
    teaching: bool = False
    weekday: int | None = Field(default=None, ge=1, le=7)
    week_type: str | None = Field(default=None, pattern="^(white|green|every)$")
    reason: str = Field(min_length=3, max_length=300)


class CalendarRead(CalendarInput):
    day: date


class ImportPreviewRead(BaseModel):
    preview_id: str
    expires_at: datetime
    created: int
    skipped: int
    errors: list[str]
    rows: list[import_preview.Lesson]
    excluded: dict[str, list[int]] = Field(default_factory=dict)
    unscheduled: int = 0
    overlapping_rows: list[int] = Field(default_factory=list)


@router.get("/unscheduled", response_model=list[UnscheduledLessonRead])
def list_unscheduled(db: DbSession = Depends(get_db)):
    return db.scalars(
        select(UnscheduledLesson).order_by(
            UnscheduledLesson.group, UnscheduledLesson.discipline, UnscheduledLesson.id
        )
    ).all()


@router.get("/calendar", response_model=list[CalendarRead])
def list_calendar(db: DbSession = Depends(get_db)):
    return [
        {
            "day": e.day,
            "teaching": e.teaching,
            "weekday": e.weekday,
            "week_type": e.week_type,
            "reason": e.reason,
        }
        for e in db.scalars(select(CalendarException).order_by(CalendarException.day))
    ]


@router.put("/calendar/{day}", response_model=CalendarRead)
def set_calendar(day: date, payload: CalendarInput, db: DbSession = Depends(get_db)):
    import_preview.lock_schedule(db)
    if db.scalar(select(Session.id).where(Session.date == day).limit(1)):
        raise HTTPException(
            409, "На дату уже созданы занятия; меняйте их явно, история защищена"
        )
    item = db.get(CalendarException, day)
    if item is None:
        item = CalendarException(day=day)
        db.add(item)
    for field, value in payload.model_dump().items():
        setattr(item, field, value)
    db.commit()
    return {"day": day, **payload.model_dump()}


@router.get(
    "",
    response_model=list[ScheduleRead],
    summary="Получить расписание",
    description=(
        "Возвращает элементы расписания с вложенными справочниками. "
        "Можно фильтровать по группе, преподавателю и ISO-дню недели."
    ),
)
def list_schedule(
    group_id: int | None = Query(default=None, description="ID учебной группы"),
    teacher_id: int | None = Query(default=None, description="ID преподавателя"),
    weekday: int | None = Query(
        default=None,
        ge=1,
        le=7,
        description="ISO-день недели: 1 — понедельник, 7 — воскресенье",
    ),
    db: DbSession = Depends(get_db),
):
    query = select(Schedule).options(
        joinedload(Schedule.group),
        joinedload(Schedule.teacher),
        joinedload(Schedule.discipline),
        joinedload(Schedule.classroom),
    )
    if group_id is not None:
        query = query.where(Schedule.group_id == group_id)
    if teacher_id is not None:
        query = query.where(Schedule.teacher_id == teacher_id)
    if weekday is not None:
        query = query.where(Schedule.weekday == weekday)
    query = query.order_by(Schedule.weekday, Schedule.starts_at)
    return db.scalars(query).unique().all()


@router.post(
    "",
    response_model=ScheduleRead,
    status_code=status.HTTP_201_CREATED,
    summary="Создать занятие в расписании",
    description="Добавляет одну запись расписания. Слот группы уникален по дню, времени начала и типу недели.",
    responses={
        409: {"description": "Слот уже занят или указаны несуществующие справочники"},
    },
)
def create_schedule_item(payload: ScheduleCreate, db: DbSession = Depends(get_db)):
    import_preview.lock_schedule(db)
    item = Schedule(**payload.model_dump())
    db.add(item)
    try:
        db.flush()
        _, skipped, conflicts = import_preview.conflicts(
            db, [import_preview.as_lesson(item)], exclude_schedule_id=item.id
        )
        if skipped or conflicts:
            raise HTTPException(
                409, "Пересечение расписания группы, преподавателя или аудитории"
            )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Слот уже занят или указаны несуществующие справочники",
        ) from None
    db.refresh(item)
    return item


@router.delete(
    "/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить запись расписания",
    description=(
        "Удаляет запись, у которой ещё нет созданных занятий. Записи с историей "
        "защищены от удаления, чтобы не потерять данные посещаемости."
    ),
    responses={
        404: {"description": "Запись расписания не найдена"},
        409: {"description": "Для записи уже есть занятия в истории"},
    },
)
def delete_schedule_item(item_id: int, db: DbSession = Depends(get_db)):
    item = db.get(Schedule, item_id)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Запись расписания не найдена")
    has_sessions = db.scalar(
        select(Session.id).where(Session.schedule_id == item_id).limit(1)
    )
    if has_sessions is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Нельзя удалить запись расписания с созданными занятиями",
        )
    db.delete(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Нельзя удалить запись расписания с созданными занятиями",
        ) from None


@router.get(
    "/template",
    summary="Скачать Excel-шаблон расписания",
    description="Возвращает построчный `.xlsx`-шаблон для загрузки расписания через `/schedule/import/preview`.",
    responses={
        200: {
            "description": "Excel-файл с шаблоном расписания",
            "content": {XLSX_MIME: {}},
        },
    },
)
def download_template():
    return Response(
        content=schedule_import.build_template(),
        media_type=XLSX_MIME,
        headers={
            "Content-Disposition": 'attachment; filename="schedule_template.xlsx"'
        },
    )


@router.post(
    "/import",
    response_model=ScheduleImportResult,
    summary="Прямой импорт расписания из Excel",
    description="Используйте предпросмотр импорта и его подтверждение.",
    deprecated=True,
    responses={
        409: {"description": "Импорт требует подтверждения предпросмотра"},
    },
)
def import_schedule(file: UploadFile = File(...), db: DbSession = Depends(get_db)):
    raise HTTPException(
        409, "Используйте /schedule/import/preview и подтверждение предпросмотра"
    )


@router.post(
    "/import/preview",
    response_model=ImportPreviewRead,
    description=(
        "Принимает книги Excel `.xls` и `.xlsx` с построчным расписанием "
        "или институтской сеткой. В выгрузке семестра учитывает разовые даты, "
        "четырёхнедельный цикл, параллельные пары и занятия без времени."
    ),
)
def preview_import(
    request: Request, file: UploadFile = File(...), db: DbSession = Depends(get_db)
):
    suffix = PurePath(file.filename or "").suffix.lower()
    if suffix not in {".xls", ".xlsx"}:
        raise HTTPException(422, "Ожидается файл Excel (.xls или .xlsx)")
    try:
        parsed = import_preview.parse(file.file, suffix=suffix)
        from_export = parsed.source_rows is not None
        if not from_export:
            lessons = parsed.lessons
            accepted, skipped, conflicts = import_preview.conflicts(db, lessons)
            errors = parsed.errors + conflicts
            excluded, skipped_at_preview = parsed.excluded, 0
            unscheduled, overlapping_rows = [], []
        else:
            accepted, unscheduled, excluded, overlapping_rows = (
                import_preview.select_export_lessons(db, parsed)
            )
            skipped = len(excluded.get("Дубликаты", ()))
            lessons, errors, skipped_at_preview = accepted, parsed.errors, skipped
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    rows = [lesson.model_dump(mode="json") for lesson in lessons]
    content = json.dumps(
        {
            "lessons": rows,
            "errors": errors,
            "skipped_at_preview": skipped_at_preview,
            "from_export": from_export,
            "unscheduled": [entry.model_dump(mode="json") for entry in unscheduled],
        },
        ensure_ascii=True,
    )
    preview = ImportPreview(
        id=str(uuid4()),
        owner_id=request.state.user.id,
        content=content,
        fingerprint=sha256(content.encode()).hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
    )
    db.add(preview)
    db.commit()
    return {
        "preview_id": preview.id,
        "expires_at": preview.expires_at,
        "created": len(accepted),
        "skipped": skipped,
        "errors": errors,
        "rows": rows,
        "excluded": excluded,
        "unscheduled": len(unscheduled),
        "overlapping_rows": overlapping_rows,
    }


@router.post(
    "/import/{preview_id}/confirm",
    response_model=ScheduleImportResult,
    response_model_exclude_none=True,
)
def confirm_import(preview_id: str, request: Request, db: DbSession = Depends(get_db)):
    import_preview.lock_schedule(db)
    preview = db.scalar(
        select(ImportPreview)
        .where(
            ImportPreview.id == preview_id,
            ImportPreview.owner_id == request.state.user.id,
        )
        .with_for_update()
    )
    if not preview:
        raise HTTPException(404, "Предпросмотр не найден")
    data = json.loads(preview.content)
    skipped_at_preview = data.get("skipped_at_preview", 0)
    if preview.confirmed:
        return ScheduleImportResult(
            created=0,
            skipped=len(data["lessons"])
            + len(data.get("unscheduled", ()))
            + skipped_at_preview,
            errors=[],
        )
    if utc(preview.expires_at) <= datetime.now(timezone.utc):
        raise HTTPException(409, "Предпросмотр истёк; загрузите файл повторно")
    if any(
        excluded_classroom(row.get("classroom"))
        for row in data["lessons"] + data.get("unscheduled", [])
    ):
        raise HTTPException(409, "Правила импорта изменились. Загрузите файл повторно.")
    lessons = [import_preview.Lesson.model_validate(row) for row in data["lessons"]]
    from_export = data.get("from_export", False)
    unscheduled = []
    if from_export:
        accepted = import_preview.new_export_lessons(db, lessons)
        pending = [
            import_preview.UnscheduledRow.model_validate(row)
            for row in data.get("unscheduled", ())
        ]
        unscheduled, repeats = import_preview.select_unscheduled(db, pending)
        skipped, errors = len(lessons) - len(accepted) + len(repeats), []
    else:
        accepted, skipped, errors = import_preview.conflicts(db, lessons)
    if data["errors"] or errors:
        raise HTTPException(
            409,
            {
                "message": "Импорт не применён; устраните ошибки",
                "errors": data["errors"] + errors,
            },
        )
    created = import_preview.apply(db, accepted, from_export=from_export)
    db.add_all(UnscheduledLesson(**entry.model_dump()) for entry in unscheduled)
    preview.confirmed = True
    db.commit()
    return ScheduleImportResult(
        created=created,
        skipped=skipped + skipped_at_preview,
        unscheduled=len(unscheduled) or None,
        errors=[],
    )


@router.get(
    "/week-type",
    response_model=WeekTypeRead,
    summary="Определить тип учебной недели",
    description="Возвращает белую или зелёную неделю для даты относительно `SEMESTER_START`.",
)
def get_week_type(
    target_date: date | None = Query(
        default=None,
        alias="date",
        description="Дата проверки. Если не указана, используется текущая дата.",
    ),
):
    """Белая или зелёная неделя для даты (по умолчанию — сегодня)."""
    resolved = target_date or current_local_date()
    return WeekTypeRead(date=resolved, week_type=week_type_for_date(resolved))
