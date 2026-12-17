import re

LECTURE_CONFIDENCE = 0.18
_HALL = re.compile(r"[Лл]\s*[-‐‑‒–—−]?\s*([0-9]+)")
_SEPARATOR = re.compile(r"[,;]+")


def excluded_classroom(number: str | None) -> bool:
    # Не пропускаем адрес микрорайона и внутри списка помещений.
    return any(
        re.fullmatch(
            r"(?:15|19)(?:микр|[мm][-‐‑‒–—−]о?н)\.?", "".join(part.casefold().split())
        )
        for part in _SEPARATOR.split(number or "")
    )


def classroom_numbers(number: str | None) -> list[str]:
    parts = []
    for token in _SEPARATOR.split(number or ""):
        token = token.strip()
        if not token:
            continue
        if token == "217205":
            parts.extend(["217", "205"])
            continue
        # Двузначный номер в корпусах 1–4 и 6 обозначает первый этаж.
        token = re.sub(r"^[1-46]-(?=[0-9]{2}$)", "1", token)
        token = re.sub(r"^[1-4]-(?=[0-9]{3}$)", "", token)
        token = re.sub(r"^0?9-+(?=[0-9]{3}$)", "9-", token)
        if token in {"221а", "221А"}:
            token = "221"
        match = _HALL.fullmatch(token)
        parts.append("Л" + match[1] if match else token)
    return list(
        dict.fromkeys(
            "Спортзал" if name.casefold() in {"спортзал", "cпортзал"} else name
            for name in parts
        )
    )


def normalize_classroom(number: str | None) -> str | None:
    return ",".join(classroom_numbers(number)) or None


def require_classroom(number: str) -> str:
    rooms = classroom_numbers(number)
    if len(rooms) != 1 or excluded_classroom(number):
        raise ValueError("Укажите одну аудиторию")
    return rooms[0]


def default_lecture_hall(number: str) -> bool:
    return number.strip() in {"219", "424", "255", "458"} or bool(
        _HALL.fullmatch(number.strip())
    )
