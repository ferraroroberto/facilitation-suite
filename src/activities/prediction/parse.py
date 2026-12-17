"""Prediction: the room guesses, before a step, which lane will do better.

It counts like a choice with three answers, in this order: lane A, lane B, a tie
(``options["choices"]``, which a session in another language words itself). The
capture's own open and close is the question's: an answer after Stop is never
counted. Once the capture is stopped the facilitator reveals the judge's verdict
(``prediction_reveal``); the server hands it to this parser as
``options["revealed"]`` (``a``, ``b`` or ``tie``) so the result carries the room's
split and the verdict together.
"""

from __future__ import annotations

from typing import Any, Optional

from src.activities.registry import parser

OUTCOMES = ("a", "b", "tie")  # the verdicts, in the order of the three answers


def _choice() -> Any:
    return parser("choice")


def parse(message: dict[str, Any], options: dict[str, Any]) -> Optional[dict[str, Any]]:
    return _choice().parse(message, options)


def step_of(options: dict[str, Any]) -> Optional[int]:
    try:
        return int(options.get("step"))
    except (TypeError, ValueError):
        return None


def aggregate(contributions: list[dict[str, Any]], options: dict[str, Any]) -> dict[str, Any]:
    result = _choice().aggregate(contributions, options)
    verdict = options.get("revealed") if options.get("revealed") in OUTCOMES else None
    right = OUTCOMES.index(verdict) if verdict else None
    for i, bar in enumerate(result["bars"]):
        bar["outcome"] = OUTCOMES[i] if i < len(OUTCOMES) else None
        bar["right"] = right is not None and i == right
    right_count = result["bars"][right]["count"] if right is not None and right < len(result["bars"]) else None
    return {**result, "step": step_of(options), "revealed": verdict,
            "right": right_count,
            "right_percent": round(100 * right_count / result["votes"]) if right_count is not None and result["votes"] else None}


def report(result: dict[str, Any]) -> dict[str, Any]:
    """The Results tab's summary line (the split and the verdict), its top list and the PDF tile label."""
    bars = result.get("bars") or []
    split = " · ".join(f"{b['key']} {b['count']}" for b in bars)
    verdict = result.get("revealed")
    verdict_text = {"a": "lane A", "b": "lane B", "tie": "a tie"}.get(verdict or "")
    step = result.get("step")
    summary = f"{result.get('votes', 0)} votes" + (f" · {split}" if bars else "")
    summary += f" · verdict: {verdict_text}" if verdict_text else " · verdict not revealed"
    return {
        "summary": (f"Step {step}: " if step else "") + summary,
        "top_label": "Votes",
        "top": [{"label": f"{b['key']} · {b['label']}", "count": b["count"]} for b in bars],
        "tile": {"a": "A", "b": "B", "tie": "="}.get(verdict or "", "–"),
    }


def value(parsed: dict[str, Any]) -> str:
    """One answer's parsed value for the Excel report."""
    return ", ".join(parsed.get("value") or [])
