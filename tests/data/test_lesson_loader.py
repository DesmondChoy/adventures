import pytest

from app.data.lesson_loader import LessonLoader, sample_question

TOPIC = "Farm Animals"
DIFFICULTY = "Reasonably Challenging"


def test_lesson_filters_match_bundled_questions() -> None:
    loader = LessonLoader()
    lessons = loader.load_all_lessons()
    topic = lessons["topic"] == TOPIC
    difficulty = lessons["difficulty"] == DIFFICULTY

    assert not lessons[topic & difficulty].empty
    assert loader.get_lessons_by_topic(TOPIC).equals(lessons[topic])
    assert loader.get_lessons_by_difficulty(DIFFICULTY).equals(lessons[difficulty])
    assert loader.get_lessons_by_topic_and_difficulty(TOPIC, DIFFICULTY).equals(
        lessons[topic & difficulty]
    )


def test_sample_question_excludes_previous_lessons() -> None:
    lessons = LessonLoader().get_lessons_by_topic_and_difficulty(TOPIC, DIFFICULTY)
    questions = lessons["question"].unique().tolist()
    assert len(questions) >= 3

    # Leave exactly three eligible questions so every draw order tests exhaustion.
    remaining = set(questions[:3])
    used = questions[3:]
    for _ in range(3):
        lesson = sample_question(TOPIC, exclude_questions=used, difficulty=DIFFICULTY)
        assert lesson["question"] in remaining
        remaining.remove(lesson["question"])
        used.append(lesson["question"])

    with pytest.raises(ValueError, match="No more available questions"):
        sample_question(TOPIC, exclude_questions=used, difficulty=DIFFICULTY)
