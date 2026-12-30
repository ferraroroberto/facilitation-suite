"""Activity plug-ins: one folder name per type, in each of three places.

A type has ``assets/activities/<type>/editor.json`` (label, icon, the options the Plan
editor shows, their defaults; ``"needs_question": false`` for a type that
shows no question, so readiness does not ask for one) beside its parser's data files,
``src/activities/<type>/parse.py`` (chat message →
contribution, contributions → result) and ``app/webapp/static/activities/<type>/`` with
``stage.js`` / ``stage.css`` (render the result on the stage). ``parse.py`` may also say how its result
reads after the session: ``report(result)`` (the Results tab's summary line,
top list and PDF tile) and ``value(parsed)`` (one answer's parsed value in the
Excel report); both fall back to something generic. ``counted(text, parsed, result)``
says which result entries an answer counts towards (the offline replay). A phone's later answer
replaces its earlier one; a type that collects several per phone names them with ``slot(message)``
(only the same slot is replaced). Adding a type = adding those folders; nothing else enumerates types.
"""

from __future__ import annotations

import importlib.util
import json
import logging
from collections.abc import Callable
from functools import cache, lru_cache
from pathlib import Path
from types import ModuleType
from typing import Any, Optional

from src.configuration.config import PROJECT_ROOT
from src.room.model import ROOM_SOURCE

logger = logging.getLogger(__name__)

PARSERS_DIR = Path(__file__).resolve().parent
DATA_DIR = PROJECT_ROOT / "assets" / "activities"  # editor.json and what a parser reads
STAGE_DIR = PROJECT_ROOT / "app" / "webapp" / "static" / "activities"  # what the browser loads


@lru_cache(maxsize=1)
def editors() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for f in sorted(DATA_DIR.glob("*/editor.json")):
        try:
            spec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.error("❌ activity %s: editor.json unreadable (%s) — type skipped", f.parent.name, exc)
            continue
        if spec.get("type") != f.parent.name:
            logger.error("❌ activity %s: editor.json type %r does not match its folder — skipped", f.parent.name, spec.get("type"))
            continue
        spec.setdefault("capture", True)
        spec.setdefault("needs_question", True)
        spec["has_stage"] = (STAGE_DIR / f.parent.name / "stage.js").is_file()
        out[spec["type"]] = spec
    return dict(sorted(out.items(), key=lambda kv: kv[1].get("order", 99)))


def defaults(activity_type: str) -> dict[str, Any]:
    spec = editors().get(activity_type) or {}
    return {o["key"]: o.get("default") for o in spec.get("options", [])}


def options_with_defaults(activity_type: str, options: dict[str, Any]) -> dict[str, Any]:
    return {**defaults(activity_type), **(options or {})}


@cache
def parser(activity_type: str) -> Optional[ModuleType]:
    """The type's ``parse.py`` (``parse(message, options)`` + ``aggregate(contributions, options)``)."""
    if activity_type not in editors():
        return None
    path = PARSERS_DIR / activity_type / "parse.py"
    if not path.is_file():
        return None
    # security-exempt: activity_type passed the editors() check above, a fixed set of committed folders
    spec = importlib.util.spec_from_file_location(f"fs_activity_{activity_type}", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:  # noqa: BLE001 — one broken plug-in must not take the live session down
        logger.exception("❌ activity %s: parse.py failed to load", activity_type)
        return None
    return module


def slot_for(activity_type: str) -> Optional[Callable[[dict[str, Any]], str]]:
    """The type's ``slot(message)``, ``None`` for a type with one answer per phone."""
    return getattr(parser(activity_type), "slot", None)


def result_for(activity_type: str, options: dict[str, Any], messages: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Parse every message and aggregate: the result the stage renders (None: no parser). With any
    phone answer among them it also carries ``sources``: ``{"room", "chat"}``, the parsed answers of each."""
    mod = parser(activity_type)
    if mod is None:
        return None
    opts = options_with_defaults(activity_type, options)
    contributions = []
    from_room = 0
    for m in messages:
        try:
            c = mod.parse(m, opts)
        except Exception:  # noqa: BLE001 — a message that breaks a parser is skipped, not fatal
            logger.exception("❌ activity %s: parse failed on message %s", activity_type, m.get("id"))
            continue
        if c is not None:
            contributions.append(c)
            from_room += m.get("source") == ROOM_SOURCE
    result = aggregate_for(activity_type, options, contributions)
    if result is not None and from_room:  # the stage shows how many came from phones and how many from the chat
        result = {**result, "sources": {"room": from_room, "chat": len(contributions) - from_room}}
    return result


def aggregate_for(activity_type: str, options: dict[str, Any], contributions: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Aggregate contributions already parsed (a frozen capture's, after Results renamed a sender) into a result."""
    mod = parser(activity_type)
    if mod is None:
        return None
    try:
        return mod.aggregate(contributions, options_with_defaults(activity_type, options))
    except Exception:  # noqa: BLE001
        logger.exception("❌ activity %s: aggregate failed", activity_type)
        return None


def preview(activity_type: str, options: dict[str, Any], answers: Optional[list[str]] = None) -> Optional[dict[str, Any]]:
    """A result from the type's sample answers (the Plan tab's stage preview)."""
    people = ["Alex", "Sam", "Jordan", "Casey", "Robin", "Jamie", "Taylor", "Morgan", "Avery", "Riley", "Quinn", "Drew"]
    texts = answers if answers is not None else (editors().get(activity_type) or {}).get("samples", [])
    msgs = [{"id": i + 1, "sender": people[i % len(people)], "text": t, "time": "18:41", "received_at": 0} for i, t in enumerate(texts)]
    return result_for(activity_type, options, msgs)


def report_for(activity_type: str, result: Optional[dict[str, Any]]) -> dict[str, Any]:
    """``{"summary", "top_label", "top": [{"label", "count"}], "tile"}`` for a frozen result."""
    label = (editors().get(activity_type) or {}).get("label") or activity_type
    answers = (result or {}).get("answers", 0)
    fallback = {"summary": f"{answers} answers · {label.lower()}", "top_label": "", "top": [], "tile": str(answers)}
    mod = parser(activity_type)
    if mod is None or result is None or not hasattr(mod, "report"):
        return fallback
    try:
        return {**fallback, **mod.report(result)}
    except Exception:  # noqa: BLE001 — a broken report must not hide the answers
        logger.exception("❌ activity %s: report failed", activity_type)
        return fallback


def counted_for(activity_type: str, text: str, parsed: Optional[dict[str, Any]],
                result: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """``{"entries": [...], "whole": bool}``: the result entries one answer counts towards and whether
    it is shown whole (the offline replay's comparison); None for a type without ``counted``."""
    mod = parser(activity_type)
    if mod is None or result is None or not hasattr(mod, "counted"):
        return None
    try:
        return mod.counted(text, parsed, result)
    except Exception:  # noqa: BLE001
        logger.exception("❌ activity %s: counted failed", activity_type)
        return None


def value_for(activity_type: str, parsed: Optional[dict[str, Any]], result: Optional[dict[str, Any]] = None) -> str:
    """One answer's parsed value as text ("" when it did not parse).

    A type whose result re-decides an answer (the map's room-aware place) reads it
    back through ``value_in``, so the report agrees with what the stage showed.
    """
    if not parsed:
        return ""
    mod = parser(activity_type)
    if mod is not None and hasattr(mod, "value"):
        try:
            return str(mod.value_in(parsed, result) if hasattr(mod, "value_in") else mod.value(parsed))
        except Exception:  # noqa: BLE001
            logger.exception("❌ activity %s: value failed", activity_type)
    return str(parsed.get("text", ""))
