"""A lesson's explanation is also copied into saved answers and summaries."""

from app.data.lesson_loader import LessonLoader, sample_question
from app.services.adventure_state_manager import AdventureStateManager
from app.services.summary.question_processor import QuestionProcessor
from app.services.websocket.summary_generator import build_learning_report
from tests.utils.generate_test_state import generate_test_state

OLD_QUESTION = "Why does helium make your voice sound squeaky when you breathe it in?"


def _assert_helium_warning(text: str) -> None:
    text = text.lower()
    assert "harmless" not in text
    assert "never inhale helium" in text
    assert "oxygen" in text


def test_music_lesson_warns_against_inhaling_helium() -> None:
    lessons = LessonLoader().get_lessons_by_topic_and_difficulty(
        "Music and Sound", "Very Challenging"
    )
    others = [q for q in lessons["question"] if "helium" not in q.lower()]
    question = sample_question("Music and Sound", others, difficulty="Very Challenging")

    assert "helium" in question["question"].lower()
    assert "breathe it in" not in question["question"].lower()
    _assert_helium_warning(question["explanation"])


async def test_resumed_lesson_corrects_saved_explanation_without_regrading() -> None:
    stored = await generate_test_state(use_mock=True)
    lesson = stored["chapters"][1]
    question = lesson["question"]
    question["question"] = OLD_QUESTION
    question["explanation"] = "The effect is harmless and wears off quickly!"
    answer = {"chosen_answer": "Wrong answer", "is_correct": False}
    lesson["response"] = {"question": question.copy(), **answer}
    stored["lesson_questions"] = [{**question, **answer}]

    state = await AdventureStateManager().reconstruct_state_from_storage(stored)
    assert state is not None
    resumed = state.chapters[1]
    _assert_helium_warning(resumed.question["explanation"])
    _assert_helium_warning(build_learning_report([resumed]))
    (reviewed,) = QuestionProcessor.extract_educational_questions(state)
    _assert_helium_warning(reviewed["explanation"])
    assert reviewed["user_answer"] == "Wrong answer"
    assert reviewed["is_correct"] is False
    assert "harmless" in question["explanation"]


async def test_summary_corrects_lessons_in_older_simulation_metadata() -> None:
    stored = await generate_test_state(use_mock=True)
    stored["chapters"] = []
    stored["lesson_questions"] = []
    old = {"question": OLD_QUESTION, "explanation": "The effect is harmless."}
    stored["metadata"]["simulation_metadata"] = {"lesson_questions": [old]}

    state = await AdventureStateManager().reconstruct_state_from_storage(stored)
    assert state is not None
    (reviewed,) = QuestionProcessor.extract_educational_questions(state)
    _assert_helium_warning(reviewed["explanation"])
    assert "harmless" in old["explanation"]
