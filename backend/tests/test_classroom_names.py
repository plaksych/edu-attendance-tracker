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
    assert [lesson.classroom for lesson in parsed.lessons] == ["Спортзал", "1-419"]
    assert not parsed.unscheduled
    for number in ("15 микр", "19 микр", "19М‑ОН", "19 м-н", "15 м-он"):
        with pytest.raises(ValidationError):
            ClassroomCreate(number=number)
