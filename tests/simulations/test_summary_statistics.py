"""The React preview reports only chapters and answers in the saved simulation."""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from tests.simulations import generate_chapter_summaries as generator


def test_empty_simulation_cli_exports_zero_counts(tmp_path):
    source = tmp_path / "empty.json"
    source.write_text(json.dumps({"story_length": 10, "chapters": []}))
    output = tmp_path / "react.json"

    subprocess.run(
        [
            sys.executable,
            generator.__file__,
            source,
            "--react-json",
            "--react-output",
            output,
        ],
        check=True,
    )

    result = json.loads(output.read_text())
    assert result["chapterSummaries"] == result["educationalQuestions"] == []
    assert result["statistics"] == {
        "chaptersCompleted": 0,
        "questionsAnswered": 0,
        "correctAnswers": 0,
        "timeSpent": "-- mins",
    }


@pytest.mark.parametrize("metadata", [{}, None, {"random_choices": None}])
async def test_summary_is_excluded_and_no_lesson_earns_no_score(
    tmp_path, monkeypatch, metadata
):
    source = tmp_path / "state.json"
    chapters = [
        {"chapter_number": 1, "chapter_type": "conclusion", "content": "The end."},
        {"chapter_number": 2, "chapter_type": "SUMMARY", "content": "Review."},
    ]
    source.write_text(
        json.dumps({"chapters": chapters, "simulation_metadata": metadata})
    )
    summarize = AsyncMock(return_value={"title": "Home", "summary": "Back home."})
    monkeypatch.setattr(generator, "generate_chapter_summary", summarize)
    monkeypatch.setattr(generator.asyncio, "sleep", AsyncMock())

    result = await generator.generate_react_summary_data(str(source))

    assert result["statistics"]["chaptersCompleted"] == 1
    assert result["statistics"]["questionsAnswered"] == 0
    assert result["statistics"]["correctAnswers"] == 0
    assert result["educationalQuestions"] == []
    assert [card["number"] for card in result["chapterSummaries"]] == [1]
    summarize.assert_awaited_once()


@pytest.mark.parametrize("question", [None, {"question": "Which star?"}])
def test_missing_question_or_answer_is_not_a_response(question):
    state = {
        "chapters": [
            {"chapter_number": 1, "chapter_type": "lesson", "question": question}
        ]
    }
    assert generator.extract_educational_questions(state) == []
    stats = generator.calculate_summary_statistics(state)
    assert stats["questionsAnswered"] == stats["correctAnswers"] == 0


def test_saved_answers_and_chapter_responses_survive_partial_data():
    path = Path(__file__).parents[1] / "memory_lane" / "chapter_10.json"
    state = json.loads(path.read_text())
    expected = [row["chosen_answer"] for row in state["lesson_questions"]]
    state["lesson_questions"] = [state["lesson_questions"][0]]
    state["lesson_questions"][0]["explanation"] = None
    state["chapters"][1]["response"] = None

    questions = generator.extract_educational_questions(state)

    assert [q["userAnswer"] for q in questions] == expected
    assert [q["isCorrect"] for q in questions] == [True, False, True]
    assert questions[1]["correctAnswer"] == "It reflects sunlight"
    stats = generator.calculate_summary_statistics(state)
    assert (stats["correctAnswers"], stats["questionsAnswered"]) == (2, 3)


def test_valid_scores_survive_duplicate_and_malformed_records():
    question = {
        "question": "Closest star?",
        "chosen_answer": "The Sun",
        "is_correct": True,
    }
    state = {
        "chapters": [
            None,
            {},
            {"chapter_number": 2, "chapter_type": "lesson", "question": question},
        ],
        "lesson_questions": [
            None,
            question,
            dict(question),
            {
                "question": "Largest planet?",
                "chosen_answer": "Venus",
                "is_correct": "false",
            },
        ],
    }

    stats = generator.calculate_summary_statistics(state)

    assert stats["chaptersCompleted"] == 1
    assert (stats["correctAnswers"], stats["questionsAnswered"]) == (1, 1)


def test_simulation_choices_and_paired_events_recover_answers_once():
    state = {
        "chapters": [
            {
                "chapter_number": 2,
                "chapter_type": "LESSON",
                "question": {
                    "question": "Which star?",
                    "answers": [{"text": "The Sun", "is_correct": True}],
                },
            },
            {"chapter_number": 5, "chapter_type": "lesson", "question": None},
        ],
        "simulation_metadata": {
            "random_choices": [None, {"chapter_number": 2, "choice_text": "The Sun"}],
            "log_events": [
                {
                    "chapter_number": 5,
                    "event": "LESSON_QUESTION",
                    "question": "Red planet?",
                },
                {
                    "chapter_number": 5,
                    "event": "LESSON_ANSWER",
                    "selected_answer": "Venus",
                    "is_correct": False,
                    "correct_answer": "Mars",
                },
            ],
        },
    }
    questions = generator.extract_educational_questions(state)
    assert [q["userAnswer"] for q in questions] == ["The Sun", "Venus"]
    assert questions[1]["correctAnswer"] == "Mars"
    stats = generator.calculate_summary_statistics(state)
    assert (stats["correctAnswers"], stats["questionsAnswered"]) == (1, 2)


def test_saved_answer_key_grades_recorded_choice_alongside_metadata_answers():
    state = {
        "chapters": [
            {
                "chapter_number": 2,
                "chapter_type": "lesson",
                "question": {"question": "Closest star?"},
            },
        ],
        "lesson_questions": [
            {"question": "Closest star?", "correct_answer": "The Sun"}
        ],
        "simulation_metadata": {
            "random_choices": [{"chapter_number": 2, "choice_text": "The Sun"}],
            "lesson_questions": [
                {
                    "question": "Red planet?",
                    "selected_answer": "Venus",
                    "is_correct": False,
                }
            ],
        },
    }
    questions = generator.extract_educational_questions(state)

    assert [(q["userAnswer"], q["isCorrect"]) for q in questions] == [
        ("The Sun", True),
        ("Venus", False),
    ]


@pytest.mark.parametrize(
    "metadata",
    [
        None,
        {"lesson_questions": None},
        {
            "lesson_questions": [
                {
                    "question": "Closest star?",
                    "chosen_answer": "Sirius",
                    "is_correct": False,
                }
            ]
        },
    ],
)
def test_optional_simulation_metadata_cannot_replace_a_saved_response(metadata):
    state = {
        "chapters": [
            {
                "chapter_number": 1,
                "chapter_type": "lesson",
                "question": {"question": "Closest star?"},
                "response": {"chosen_answer": "The Sun", "is_correct": True},
            }
        ],
        "simulation_metadata": metadata,
    }
    (question,) = generator.extract_educational_questions(state)

    assert question["userAnswer"] == "The Sun"
    assert question["isCorrect"] is True


def test_extraction_error_does_not_guess_half_correct(monkeypatch):
    def fail(_state):
        raise ValueError("invalid question data")

    monkeypatch.setattr(generator, "extract_educational_questions", fail)
    state = {"chapters": [{"chapter_type": "lesson"}] * 2}
    with pytest.raises(ValueError, match="invalid question data"):
        generator.calculate_summary_statistics(state)


def test_simulation_can_read_lesson_results_from_stored_metadata():
    state = {
        "metadata": {
            "simulation_metadata": {
                "lesson_questions": [
                    {
                        "question": "Red planet?",
                        "chosen_answer": "Mars",
                        "is_correct": True,
                    },
                ],
            },
        },
    }
    (answer,) = generator.extract_educational_questions(state)
    assert answer["question"] == "Red planet?"
    assert answer["userAnswer"] == "Mars"
    stats = generator.calculate_summary_statistics(state)
    assert (stats["correctAnswers"], stats["questionsAnswered"]) == (1, 1)
