"""Shared, versioned reading material for the biochemistry credit."""

import json
from functools import lru_cache
from pathlib import Path

CONTENT_DIR = Path(__file__).resolve().parents[1] / "generated_courses" / "biochemistry_credit"


@lru_cache(maxsize=1)
def catalog() -> dict:
    with (CONTENT_DIR / "catalog.json").open(encoding="utf-8") as file:
        return json.load(file)


@lru_cache(maxsize=1)
def ticket_catalog() -> dict:
    with (CONTENT_DIR / "tickets.json").open(encoding="utf-8-sig") as file:
        return json.load(file)


def ticket(number: int) -> dict | None:
    tickets = ticket_catalog()["tickets"]
    return tickets[number - 1] if 1 <= number <= len(tickets) else None


@lru_cache(maxsize=65)
def question(number: int) -> dict | None:
    if not 1 <= number <= catalog()["question_count"]:
        return None
    with (CONTENT_DIR / "answers" / f"{number:02}.json").open(encoding="utf-8") as file:
        return json.load(file)


def diagram_path(number: int, index: int) -> Path | None:
    answer = question(number)
    if answer is None or not 1 <= index <= len(answer["diagrams"]):
        return None
    path = CONTENT_DIR / "diagrams" / f"{number:02}-{index}.jpg"
    return path if path.is_file() else None
