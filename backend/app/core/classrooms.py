import re


def excluded_classroom(number: str | None) -> bool:
    return bool(re.fullmatch(r"(?:15|19)\s*микр\.?", (number or "").strip().casefold()))


def normalize_classroom(number: str | None) -> str | None:
    if not number:
        return None
    number = number.strip()
    key = number.casefold()
    # В расписании первая буква иногда латинская.
    if key in {"спортзал", "cпортзал"}:
        return "Спортзал"
    return number or None


def require_classroom(number: str) -> str:
    normalized = normalize_classroom(number)
    if not normalized or excluded_classroom(normalized):
        raise ValueError("Укажите номер или название аудитории")
    return normalized
