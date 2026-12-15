from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.models import WeekType


def current_local_date() -> date:
    """Текущая календарная дата в часовом поясе учебного расписания."""
    return datetime.now(ZoneInfo(settings.timezone)).date()


def week_phase_for_date(target: date) -> int:
    """Фаза 1–4 от понедельника первой белой недели семестра."""
    anchor = settings.semester_start
    anchor_monday = anchor - timedelta(days=anchor.isoweekday() - 1)
    target_monday = target - timedelta(days=target.isoweekday() - 1)
    weeks_passed = (target_monday - anchor_monday).days // 7
    return weeks_passed % 4 + 1


def week_type_for_date(target: date) -> WeekType:
    return WeekType.white if week_phase_for_date(target) % 2 else WeekType.green
