"""Regression tests for summary question and chapter processors."""

from typing import Any

from app.models.story import (
    AdventureState,
    ChapterContent,
    ChapterData,
    ChapterType,
    LessonResponse,
    StoryChoice,
)
from app.services.summary.chapter_processor import ChapterProcessor
from app.services.summary.question_processor import QuestionProcessor
from app.services.summary.stats_processor import StatsProcessor


def _chapter(
    number: int,
    chapter_type: ChapterType,
    *,
    content: str | None = None,
    question: dict[str, Any] | None = None,
    response: LessonResponse | None = None,
) -> ChapterData:
    chapter_content = content or f"Chapter {number} content"
    choices = (
        [
            StoryChoice(text=f"Choice {index}", next_chapter=f"path-{index}")
            for index in range(1, 4)
        ]
        if chapter_type == ChapterType.STORY
        else []
    )
    return ChapterData(
        chapter_number=number,
        content=chapter_content,
        chapter_type=chapter_type,
        chapter_content=ChapterContent(content=chapter_content, choices=choices),
        question=question,
        response=response,
    )


def test_questions_prefer_state_lesson_questions() -> None:
    state = AdventureState(
        current_chapter_id="chapter-1",
        chapters=[_chapter(1, ChapterType.LESSON)],
        lesson_questions=[
            {
                "question": "Which material conducts electricity?",
                "chosen_answer": "Copper",
                "is_correct": True,
                "explanation": "Copper contains mobile electrons.",
            }
        ],
    )

    questions = QuestionProcessor.extract_educational_questions(state)

    assert questions == [
        {
            "question": "Which material conducts electricity?",
            "user_answer": "Copper",
            "is_correct": True,
            "explanation": "Copper contains mobile electrons.",
        }
    ]


def test_questions_fall_back_to_lesson_chapters() -> None:
    question = {
        "question": "What does a habitat provide?",
        "answers": [
            {"text": "Food and shelter", "is_correct": True},
            {"text": "Only sunlight", "is_correct": False},
        ],
        "explanation": "Habitats meet an organism's needs.",
    }
    response = LessonResponse(
        question=question,
        chosen_answer="Only sunlight",
        is_correct=False,
    )
    state = AdventureState(
        current_chapter_id="chapter-1",
        chapters=[
            _chapter(
                1,
                ChapterType.LESSON,
                question=question,
                response=response,
            )
        ],
    )

    questions = QuestionProcessor.extract_educational_questions(state)

    assert questions[0]["user_answer"] == "Only sunlight"
    assert questions[0]["is_correct"] is False
    assert questions[0]["correct_answer"] == "Food and shelter"


def test_questions_supply_reflection_when_no_lessons_exist() -> None:
    state = AdventureState(
        current_chapter_id="chapter-1",
        chapters=[_chapter(1, ChapterType.CONCLUSION)],
    )

    questions = QuestionProcessor.extract_educational_questions(state)

    assert len(questions) == 1
    assert questions[0]["question"] == "Did you enjoy your adventure?"
    assert "user_answer" not in questions[0]
    assert "is_correct" not in questions[0]


def test_chapter_summaries_use_stored_values_and_content_fallbacks() -> None:
    state = AdventureState(
        current_chapter_id="chapter-2",
        story_length=2,
        chapters=[
            _chapter(1, ChapterType.STORY, content="The explorer enters a cave."),
            _chapter(2, ChapterType.CONCLUSION, content="The explorer returns home."),
        ],
        chapter_summaries=["A mysterious cave appears."],
        summary_chapter_titles=["Into the Cave"],
    )

    summaries = ChapterProcessor.extract_chapter_summaries(state)

    assert summaries[0] == {
        "number": 1,
        "title": "Into the Cave",
        "summary": "A mysterious cave appears.",
        "chapter_type": "story",
    }
    assert summaries[1]["summary"] == "The explorer returns home."
    assert summaries[1]["chapter_type"] == "conclusion"


def test_summary_chapters_are_excluded_from_memory_lane() -> None:
    state = AdventureState(
        current_chapter_id="summary",
        story_length=1,
        chapters=[
            _chapter(1, ChapterType.CONCLUSION),
            _chapter(2, ChapterType.SUMMARY),
        ],
    )

    summaries = ChapterProcessor.extract_chapter_summaries(state)

    assert [summary["number"] for summary in summaries] == [1]


def test_statistics_exclude_unanswered_questions() -> None:
    assert StatsProcessor._calculate_question_stats([]) == (0, 0)
    assert StatsProcessor._calculate_question_stats([{"question": "Reflect?"}]) == (
        0,
        0,
    )


def test_lesson_without_a_response_is_not_a_wrong_answer() -> None:
    state = AdventureState(
        current_chapter_id="chapter-1",
        chapters=[
            _chapter(1, ChapterType.LESSON, question={"question": "Still thinking?"})
        ],
    )
    assert QuestionProcessor.extract_educational_questions(state) == []


def test_question_aliases_do_not_turn_bad_data_into_correct_answers() -> None:
    state = AdventureState(
        current_chapter_id="chapter-1",
        lesson_questions=[
            {"question": "Missing?", "chosen_answer": None, "is_correct": True},
            {"question": "Invalid?", "userAnswer": "No", "isCorrect": "false"},
            {
                "question": "Real?",
                "userAnswer": "No",
                "isCorrect": False,
                "correctAnswer": "Yes",
            },
            {"question": "Real?", "selected_answer": "No", "is_correct": False},
        ],
    )
    assert QuestionProcessor.extract_educational_questions(state) == [
        {
            "question": "Real?",
            "user_answer": "No",
            "is_correct": False,
            "correct_answer": "Yes",
            "explanation": "",
        }
    ]


def test_simulation_answers_use_the_saved_key_when_the_grade_is_missing() -> None:
    state = AdventureState(
        current_chapter_id="chapter-1",
        metadata={
            "simulation_metadata": {
                "lesson_questions": [
                    {
                        "question": "Closest star?",
                        "selected_answer": "Sun",
                        "correct_answer": "Sun",
                    },
                    {
                        "question": "Red planet?",
                        "chosen_answer": "Venus",
                        "answers": [{"text": "Mars", "is_correct": True}],
                    },
                ]
            }
        },
    )
    questions = QuestionProcessor.extract_educational_questions(state)
    assert [(q["user_answer"], q["is_correct"]) for q in questions] == [
        ("Sun", True),
        ("Venus", False),
    ]
    assert questions[1]["correct_answer"] == "Mars"


def test_recap_extraction_does_not_relabel_an_unfinished_adventure() -> None:
    state = AdventureState(
        current_chapter_id="chapter-1", chapters=[_chapter(1, ChapterType.STORY)]
    )
    summaries = ChapterProcessor.extract_chapter_summaries(state)
    assert summaries[0]["chapter_type"] == "story"
    assert state.chapters[0].chapter_type == ChapterType.STORY


def test_no_measurements_produce_no_invented_score_or_duration() -> None:
    state = AdventureState(
        current_chapter_id="chapter-1", chapters=[_chapter(1, ChapterType.CONCLUSION)]
    )
    assert StatsProcessor.calculate_adventure_statistics(state, []) == {
        "chapters_completed": 1,
        "questions_answered": 0,
        "correct_answers": 0,
        "time_spent": "-- mins",
    }
