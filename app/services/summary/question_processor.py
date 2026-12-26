"""Build question reviews from recorded answers in current and older saves."""

from typing import Any

from app.models.story import AdventureState, ChapterType, LessonResponse


def _text(data: dict, *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


class QuestionProcessor:
    """Read recorded lesson results without inventing a selection or a grade."""

    @staticmethod
    def normalize_question(data: dict) -> dict[str, Any] | None:
        """Normalize the aliases used by lesson responses, imports and simulations."""
        question = _text(data, "question")
        answer = _text(
            data, "chosen_answer", "userAnswer", "user_answer", "selected_answer"
        )
        if not question or not answer or answer in {"No answer", "No answer recorded"}:
            return None

        correct_answer = _text(data, "correct_answer", "correctAnswer")
        options = data.get("answers")
        if not correct_answer and isinstance(options, list):
            for option in options:
                if isinstance(option, dict) and option.get("is_correct") is True:
                    correct_answer = _text(option, "text")
                    if correct_answer:
                        break

        grade = data.get("is_correct", data.get("isCorrect"))
        if grade is None and correct_answer:
            grade = answer == correct_answer
        if not isinstance(grade, bool):
            return None

        result = {
            "question": question,
            "user_answer": answer,
            "is_correct": grade,
            "explanation": _text(data, "explanation"),
        }
        if not grade and correct_answer:
            result["correct_answer"] = correct_answer
        return result

    @classmethod
    def extract_educational_questions(
        cls, state: AdventureState
    ) -> list[dict[str, Any]]:
        """Keep lesson order. Prefer saved results, then responses, then simulation data."""
        lessons = [ch for ch in state.chapters if ch.chapter_type == ChapterType.LESSON]
        questions = {}
        for chapter in lessons:
            response = chapter.response
            question = chapter.question or {}
            if isinstance(response, LessonResponse):
                question = {**response.question, **question}
            text = _text(question, "question")
            if not text:
                continue

            # The selected answer and the answer key can be in different copies.
            # Use only a row for this question, never a positional match.
            for row in state.lesson_questions:
                if _text(row, "question") != text:
                    continue
                result = cls.normalize_question({**question, **row})
                if result:
                    if not result["explanation"]:
                        result["explanation"] = _text(question, "explanation")
                    questions.setdefault(text, result)
                    break

            if text not in questions and isinstance(response, LessonResponse):
                result = cls.normalize_question(
                    {
                        **question,
                        "chosen_answer": response.chosen_answer,
                        "is_correct": response.is_correct,
                    }
                )
                if result:
                    questions[text] = result

        # Older exports can contain results without corresponding lesson chapters.
        for row in state.lesson_questions:
            if result := cls.normalize_question(row):
                questions.setdefault(result["question"], result)
        prompts = []
        simulation = state.metadata.get("simulation_metadata")
        if isinstance(simulation, dict):
            rows = simulation.get("lesson_questions")
            if isinstance(rows, list):
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    if result := cls.normalize_question(row):
                        questions.setdefault(result["question"], result)
                    elif _text(row, "question") and _text(row, "explanation"):
                        # Older simulations stored lesson material without a selection.
                        prompts.append(
                            {
                                "question": row["question"],
                                "explanation": row["explanation"],
                            }
                        )

        if not questions and not lessons:
            return prompts or [{"question": "Did you enjoy your adventure?"}]
        return list(questions.values())
