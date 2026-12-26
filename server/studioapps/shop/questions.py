"""What a buyer is asked about a product, and checking their answers.

A product has its own list of questions, asked once for each one bought: two birth charts in one
order are two sets of answers. Dates and times are kept just as they're given, as local time where
it happened, and never converted; a time that isn't known is kept as not known.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator

from . import given as sent
from . import places
from .config import Settings
from .schemas import Strict

Kind = Literal["text", "long", "choice", "tick", "number", "date", "time", "place", "email", "phone", "picture"]
KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class Question(Strict):
    key: Annotated[str, Field(max_length=40)]
    """Its name for other apps, such as birth_date."""
    label: Annotated[str, Field(min_length=1, max_length=200)]
    kind: Kind = "text"
    help: Annotated[str, Field(max_length=300)] = ""
    required: bool = True
    options: list[Annotated[str, Field(min_length=1, max_length=100)]] = []
    """The choices, for a choice."""
    unknown: bool = False
    """A time: offer "I don't know the time"."""
    most: Annotated[int, Field(ge=0, le=5000)] = 0
    """The most letters. 0: 200 for a line, 2000 for longer."""

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        if not KEY.match(value):
            raise ValueError("use small letters, digits and _")
        return value

    @model_validator(mode="after")
    def _choices(self) -> Question:
        if self.kind == "choice" and len(self.options) < 2:
            raise ValueError(f"{self.label}: give at least two choices")
        return self

    @property
    def limit(self) -> int:
        return self.most or (2000 if self.kind == "long" else 200)


def check(questions: list[Question]) -> list[Question]:
    keys = [q.key for q in questions]
    if len(set(keys)) != len(keys):
        raise ValueError("two questions have the same name for other apps")
    return questions


BIRTH: list[dict[str, Any]] = [
    {"key": "name", "label": "Name for the report", "kind": "text"},
    {"key": "birth_date", "label": "Date of birth", "kind": "date"},
    {"key": "birth_time", "label": "Time of birth", "kind": "time", "unknown": True,
     "help": "As exact as you can, from a birth certificate if you have one."},
    {"key": "birth_place", "label": "Place of birth", "kind": "place", "help": "The town or city, then choose it from the list."},
    {"key": "focus", "label": "Anything you'd like it to focus on", "kind": "long", "required": False, "most": 600},
]  # fmt: skip

SETS: list[dict[str, Any]] = [
    {"id": "birth", "name": "Birth details", "content": BIRTH},
    {"id": "birth_date", "name": "Date of birth only", "content": [{"key": "birth_date", "label": "Date of birth", "kind": "date"}]},
    {"id": "colour_size", "name": "Colour and size", "content": [
        {"key": "colour", "label": "Colour", "kind": "choice", "options": ["Black", "White", "Navy"]},
        {"key": "size", "label": "Size", "kind": "choice", "options": ["S", "M", "L", "XL", "2XL"]},
    ]},
    {"id": "own_picture", "name": "Their own picture", "content": [
        {"key": "picture", "label": "Your picture", "kind": "picture", "help": "A JPEG, PNG or WebP, up to 20 MB. The bigger it is, the better it prints."},
    ]},
    {"id": "event", "name": "A date, time and place", "content": [
        {"key": "event_date", "label": "Date", "kind": "date"},
        {"key": "event_time", "label": "Time", "kind": "time", "unknown": True},
        {"key": "event_place", "label": "Place", "kind": "place"},
    ]},
    {"id": "personal", "name": "Name and message to add", "content": [
        {"key": "name", "label": "Name to put on it", "kind": "text"},
        {"key": "message", "label": "Message", "kind": "long", "required": False, "most": 300},
    ]},
]  # fmt: skip


def _digits(value: str) -> int:
    return sum(c.isdigit() for c in value)


def read(
    settings: Settings, conn: sqlite3.Connection, questions: list[Question], form: dict[str, str]
) -> tuple[dict[str, Any], dict[str, str], dict[str, list[dict[str, Any]]]]:
    """A filled-in form: (the answers, what's wrong by question, towns to choose between)."""
    answers: dict[str, Any] = {}
    wrong: dict[str, str] = {}
    choose: dict[str, list[dict[str, Any]]] = {}
    for q in questions:
        given = " ".join(form.get(q.key, "").split()) if q.kind != "long" else form.get(q.key, "").strip()
        if q.kind == "tick":
            if q.required and not given:
                wrong[q.key] = "Tick this to go on."
            answers[q.key] = bool(given)
            continue
        if q.kind == "time":
            if q.unknown and form.get(f"{q.key}_unknown"):
                answers[q.key] = {"known": False, "time": None}
                continue
            if not given:
                if q.required:
                    wrong[q.key] = (
                        "Put in the time, or tick that you don't know it." if q.unknown else "Put in the time."
                    )
                continue
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?", given):
                wrong[q.key] = "Write the time like 06:42."
                continue
            answers[q.key] = {"known": True, "time": given}
            continue
        if not given:
            if q.required:
                wrong[q.key] = {"choice": "Choose one.", "picture": "Choose a picture."}.get(q.kind, "This is needed.")
            continue
        if q.kind == "picture":
            kept = sent.about(conn, given)
            if kept is None:
                wrong[q.key] = "Choose the picture again."
            else:
                answers[q.key] = kept
            continue
        if len(given) > q.limit:
            wrong[q.key] = f"That's too long: {q.limit} letters at most."
        elif q.kind == "choice" and given not in q.options:
            wrong[q.key] = "Choose one from the list."
        elif q.kind == "email" and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", given):
            wrong[q.key] = "That doesn't look like an email address."
        elif q.kind == "phone" and not 6 <= _digits(given) <= 16:
            wrong[q.key] = "That doesn't look like a phone number."
        elif q.kind == "number":
            try:
                number = float(given)
                answers[q.key] = int(number) if number == int(number) else number
            except (ValueError, OverflowError):
                wrong[q.key] = "Put in a number."
        elif q.kind == "date":
            try:
                answers[q.key] = date.fromisoformat(given).isoformat()
            except ValueError:
                wrong[q.key] = "Write the date like 1985-03-14."
        elif q.kind == "place":
            _place(settings, q.key, given, form, answers, choose)
        else:
            answers[q.key] = given
    return answers, wrong, choose


def _place(
    settings: Settings, key: str, given: str, form: dict[str, str], answers: dict[str, Any],
    choose: dict[str, list[dict[str, Any]]],
) -> None:  # fmt: skip
    found = places.settle(settings, given)
    if isinstance(found, dict):
        answers[key] = {
            **{k: v for k, v in found.items() if k not in ("label", "short")},
            "label": found["label"],
            "found": True,
        }
        return
    if found and form.get(f"{key}_as_typed") != given:
        choose[key] = found
        return
    if not found and form.get(f"{key}_as_typed") != given:
        choose[key] = []
        return
    answers[key] = {"label": given, "found": False}  # as they typed it: someone checks it


def needs_check(answers: dict[str, Any]) -> bool:
    return any(isinstance(v, dict) and v.get("found") is False for v in answers.values())


def words(value: Any) -> str:
    """An answer as people read it."""
    if value is None:
        return "Not answered"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):
        if "known" in value:
            return str(value["time"]) if value["known"] else "Not known"
        if "picture" in value:
            return str(value.get("name") or "A picture")
        zone = f" ({value['time_zone']})" if value.get("time_zone") else ""
        return f"{value.get('label', '')}{zone}"
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        d = date.fromisoformat(value)
        return f"{d.day} {d:%B} {d.year}"
    return str(value)


def shown(questions: list[dict[str, Any]], answers: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Questions with their answers, for a page or a screen."""
    if answers is None:
        return []
    return [
        {"key": q["key"], "label": q["label"], "kind": q.get("kind", "text"), "value": answers.get(q["key"]),
         "words": words(answers.get(q["key"]))}
        for q in questions
    ]  # fmt: skip


def summary(questions: list[dict[str, Any]], answers: dict[str, Any] | None, private: bool = False) -> str:
    """Enough of the answers to tell one from another: "Black · L", or a name. Only choices and the
    first line of writing, unless `private` (the buyer's own cart page) asks for the rest."""
    found, named = [], False
    for q in questions:
        value = (answers or {}).get(q["key"])
        kind = q.get("kind", "text")
        if value is None or value == "" or kind in ("long", "tick"):
            continue
        if private or kind == "choice" or (kind == "text" and not named):
            found.append(words(value))
        named = named or kind == "text"
    return " · ".join(found)
