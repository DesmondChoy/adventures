"""Content corrections for lessons embedded in saved adventures."""

from typing import Any

_OLD_HELIUM_QUESTION = (
    "Why does helium make your voice sound squeaky when you breathe it in?"
)


def correct_saved_helium_lesson(state: dict[str, Any]) -> dict[str, Any]:
    """Correct the old lesson on read, preserving the original record and grades."""
    corrected = state.copy()
    if state.get("question") == _OLD_HELIUM_QUESTION:
        corrected["question"] = "Why can helium make a voice sound squeaky?"
        corrected["explanation"] = (
            "Never inhale helium. It can take the place of the oxygen your body needs. "
            "Sound travels faster in helium than in air, so the throat and mouth "
            "amplify higher frequencies."
        )

    # Chapters, graded responses and simulation summaries store their own copies.
    for key in ("chapters", "lesson_questions"):
        items = state.get(key)
        if isinstance(items, list):
            corrected[key] = [
                correct_saved_helium_lesson(item) if isinstance(item, dict) else item
                for item in items
            ]
    for key in ("question", "response", "metadata", "simulation_metadata"):
        item = state.get(key)
        if isinstance(item, dict):
            corrected[key] = correct_saved_helium_lesson(item)
    return corrected
