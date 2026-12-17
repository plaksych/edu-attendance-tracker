from app.services.import_preview import _parse_rows, EXPORT_HEADERS

import pytest
from pydantic import ValidationError

from app.schemas.catalog import ClassroomCreate
from app.services.schedule_import import EXPECTED_HEADERS
from app.services.timetable_import import _split_room_text


@pytest.mark.parametrize("number", ["спортзал", "СПОРТЗАЛ", "Спортзал", "Cпортзал"])
def test_gym_variants(number):
    assert _split_room_text(number + " пр.") == ("Спортзал", "пр.")
    assert ClassroomCreate(number=number).number == "Спортзал"


@pytest.mark.parametrize("headers", [EXPECTED_HEADERS, EXPORT_HEADERS])
def test_skip_invalid_rows_before_catalog_creation(headers):
    rows = [list(headers)]
    for number in (
        "19 МИКР.",
        "15 микр",
        "19 м-н",
        "15 м-он",
        "19м-он",
        "Cпортзал",
        "1-419",
    ):
        data = dict(
            group="А",
            teacher="Петров",
            discipline="Скульптура",
            weekday=1,
            starts_at="09:00",
            ends_at="10:00",
            time_range="09:00-10:00",
            classroom=number,
            date="2026-12-17",
        )
        rows.append([data.get(key) for key in headers.values()])
    parsed = _parse_rows(iter(rows))
    assert parsed.excluded == {"Исключённые аудитории": [2, 3, 4, 5, 6]}
    assert [lesson.classroom for lesson in parsed.lessons] == ["Спортзал", "419"]
    assert not parsed.unscheduled
    for number in ("15 микр", "19 микр", "19М‑ОН", "19 м-н", "15 м-он"):
        with pytest.raises(ValidationError):
            ClassroomCreate(number=number)


def test_room_aliases():
    from app.core.classrooms import classroom_numbers

    assert classroom_numbers("л-5,Л5,456,455,Л-6") == ["Л5", "456", "455", "Л6"]
    assert classroom_numbers("217205,221А,221а,221") == ["217", "205", "221"]
    assert classroom_numbers("2-458,458,09-303,9--327,9-424") == [
        "458",
        "9-303",
        "9-327",
        "9-424",
    ]
    with pytest.raises(ValidationError):
        ClassroomCreate(number="217205")


def test_import_combined_room(world):
    from app.models import Schedule
    from app.services.import_preview import Lesson, apply

    _, factory = world
    with factory() as db:
        lesson = Lesson(
            group="G",
            discipline="D",
            classroom="217205,л-6,217",
            weekday=1,
            starts_at="09:00",
            ends_at="10:30",
        )
        assert apply(db, [lesson]) == 1
        db.expire_all()
        schedule = db.query(Schedule).order_by(Schedule.id.desc()).first()
        assert schedule.classroom.number == "217"
        assert {r.number: r.lecture_hall for r in schedule.extra_classrooms} == {
            "205": False,
            "Л6": True,
        }


@pytest.mark.parametrize("headers", [EXPECTED_HEADERS, EXPORT_HEADERS])
def test_first_floor_and_separate_buildings(headers):
    rows = [list(headers)]
    for number in ("3-10", "4-04", "6-12", "7-1", "7-31", "9-303", "2-458", "217205"):
        data = dict(
            group="А",
            teacher="Петров",
            discipline="Механика",
            weekday=1,
            starts_at="09:00",
            ends_at="10:00",
            time_range="09:00-10:00",
            classroom=number,
            date="2026-12-17",
        )
        rows.append([data.get(key) for key in headers.values()])
    assert [item.classroom for item in _parse_rows(iter(rows)).lessons] == [
        "110",
        "104",
        "112",
        "7-1",
        "7-31",
        "9-303",
        "458",
        "217,205",
    ]
