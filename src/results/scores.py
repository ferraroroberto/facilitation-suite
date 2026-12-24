"""The score CSV: one row per participant per step of every frozen score board capture.

It reads what the other exports read (``live/captures/<item>.json``): hidden
answers and excluded senders are left out, a merged name shows under the name it
was merged into, and each phone's later line for a step is the one kept. Names
are the nicknames the phones joined with; nothing else about a person is in the
file.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any, Optional

from src.activities.registry import parser
from src.results.aliases import Excluded, read_aliases
from src.results.collect import frozen_captures
from src.safe_files.safe_export import safe_csv_writer
from src.sessions.model import Session

SCORE_TYPE = "score_board"
_LANE_COLUMNS = ("tests passed", "tests total", "app started", "page errors", "lines", "status spellings")
HEADER = ["Activity", "Nickname", "Step", *[f"{lane} {c}" for lane in ("A", "B") for c in _LANE_COLUMNS]]
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def _text(value: str) -> str:
    """A nickname or title as a spreadsheet shows it, never as a formula it runs."""
    return f"'{value}" if value.startswith(_FORMULA) else value


def _lane(lane: dict[str, Any]) -> list[Any]:
    """``unknown`` stays unknown; lines and statuses of an app that did not start may be absent."""
    return [lane["passed"], lane["total"], "yes" if lane["started"] else "no",
            "unknown" if lane["page_errors"] is None else lane["page_errors"],
            "" if lane["loc"] is None else lane["loc"], "" if lane["statuses"] is None else lane["statuses"]]


def score_csv(folder: Path, session: Session) -> Optional[str]:
    """The CSV text (a BOM first, so Excel reads it as UTF-8); ``None`` with no score board captured."""
    boards = {iid: fr for iid, fr in frozen_captures(folder).items() if fr["item"].get("type") == SCORE_TYPE}
    plugin = parser(SCORE_TYPE)
    if not boards or plugin is None:
        return None
    aliases = read_aliases(folder)
    excluded = Excluded(session.excluded_senders, aliases)
    out = io.StringIO()
    rows = safe_csv_writer(out, lineterminator="\n")
    rows.writerow(HEADER)
    for frozen in boards.values():
        title = str(frozen["item"].get("title") or frozen["item"].get("question") or "Score board")
        counted = [a["parsed"] for a in frozen.get("answers") or []
                   if a.get("parsed") and not a.get("hidden") and a.get("sender", "") not in excluded]
        named = [(aliases.canonical(c["sender"]) if c.get("sender") else "", c) for c in plugin.latest(counted)]
        for name, c in sorted(named, key=lambda row: (row[0].casefold(), row[1]["step"])):
            rows.writerow([_text(" ".join(title.split())), _text(name), c["step"], *_lane(c["a"]), *_lane(c["b"])])
    return "﻿" + out.getvalue()
