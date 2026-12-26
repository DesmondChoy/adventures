"""
Generate All Chapters for Learning Odyssey

This script simulates a user going through the Learning Odyssey app experience
to generate ten chapters. It randomly selects a story category and lesson topic,
then makes random choices for each chapter to complete the adventure.

Usage:
    python tests/simulations/generate_all_chapters.py [--category CATEGORY] [--topic TOPIC]

Example:
    python tests/simulations/generate_all_chapters.py --category "enchanted_forest_tales" --topic "Singapore History"
"""

import argparse
import asyncio
import json
import logging
import os
import random
import sys
import time
import urllib.parse
import uuid
from datetime import datetime
from typing import Any

import websockets
from pydantic import Field
from websockets.asyncio.client import ClientConnection

# Add the project root to the Python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

# Import app components
from app.data.lesson_loader import LessonLoader
from app.data.story_loader import StoryLoader
from app.models.story import (
    AdventureState,
    ChapterContent,
    ChapterData,
    ChapterType,
    LessonResponse,
    StoryChoice,
    StoryResponse,
)
from app.services.chapter_manager import ChapterManager
from app.utils.logging_config import JsonLogFormatter
from tests.simulations.protocol import STORY_LENGTH, read_chapter, read_summary

# Constants
MAX_RETRIES = 5  # maximum number of connection retries
RETRY_DELAY = 2  # base delay in seconds for exponential backoff

# Generate unique run ID and timestamp for this simulation run
run_id = str(uuid.uuid4())[:8]
timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
log_filename = f"logs/simulations/generate_all_chapters_{timestamp}_{run_id}.log"

logger = logging.getLogger(__name__)


def configure_logging():
    """Set up the command's handlers only when invoked as a script."""
    os.makedirs("logs/simulations", exist_ok=True)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    file_handler = logging.FileHandler(log_filename)
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    for handler in (file_handler, console_handler):
        handler.setFormatter(JsonLogFormatter())
        logger.addHandler(handler)


class SimulationState(AdventureState):
    """Extended AdventureState for simulation purposes."""

    simulation_metadata: dict[str, Any] = Field(
        default_factory=dict, description="Metadata specific to the simulation run"
    )

    def __init__(self, *args, **kwargs):
        # Initialize with default values
        if "simulation_metadata" not in kwargs:
            kwargs["simulation_metadata"] = {
                "run_id": run_id,
                "timestamp": datetime.now().isoformat(),
                "random_choices": [],
            }
        super().__init__(*args, **kwargs)

    def record_choice(self, chapter_number: int, choice_text: str, choice_id: str):
        """Record a choice made during simulation."""
        if "random_choices" not in self.simulation_metadata:
            self.simulation_metadata["random_choices"] = []

        self.simulation_metadata["random_choices"].append(
            {
                "chapter_number": chapter_number,
                "choice_text": choice_text,
                "choice_id": choice_id,
                "timestamp": datetime.now().isoformat(),
            }
        )
        logger.info(
            "EVENT:CHOICE_SELECTED",
            extra={
                "chapter_number": chapter_number,
                "choice_id": choice_id,
                "choice_text": choice_text,
                "timestamp": datetime.now().isoformat(),
                "run_id": run_id,
            },
        )

    def save_to_file(self, filename=None):
        """Save the entire simulation state to a file."""
        if filename is None:
            timestamp = datetime.now().strftime("%Y-%m-%d_%H:%M")
            filename = f"logs/simulations/simulation_state_{timestamp}_{run_id}.json"

        # Ensure directory exists
        os.makedirs(os.path.dirname(filename), exist_ok=True)

        # Check the assembled chapters before exposing this file to summary tools.
        state_json = self.model_dump_json(indent=2)
        AdventureState.model_validate_json(state_json)
        with open(filename, "w") as f:
            f.write(state_json)

        logger.info(f"Saved simulation state to {filename}")
        return filename


def print_separator(title=""):
    """Print a visual separator with optional title."""
    width = 80
    if title:
        padding = (width - len(title) - 2) // 2
        print("\n" + "=" * padding + f" {title} " + "=" * padding)
    else:
        print("\n" + "=" * width)


def load_story_data():
    """Load story data from individual YAML files."""
    try:
        loader = StoryLoader()
        return loader.load_all_stories()
    except Exception as e:
        logger.error(f"Failed to load story data: {e}")
        return {"story_categories": {}}


def load_lesson_data():
    """Load lesson data from CSV files in the lessons directory."""
    try:
        loader = LessonLoader()
        return loader.load_all_lessons()
    except Exception as e:
        logger.error(f"Failed to load lesson data: {e}")
        return None


def get_random_story_category(story_data):
    """Randomly select a story category."""
    categories = list(story_data["story_categories"].keys())
    return random.choice(categories)


def get_random_lesson_topic(lesson_df):
    """Randomly select a lesson topic."""
    topics = lesson_df["topic"].unique()
    return random.choice(topics)


async def establish_websocket_connection(
    uri: str, retry_count: int = 0
) -> ClientConnection | None:
    """Establish a WebSocket connection with retry logic."""
    if retry_count >= MAX_RETRIES:
        logger.error("Max retries reached")
        return None

    try:
        ws = await websockets.connect(uri)
        logger.info("WebSocket connection established")
        return ws
    except Exception as e:
        logger.error(f"Unexpected error during connection: {e}")
        if retry_count < MAX_RETRIES - 1:
            backoff_delay = RETRY_DELAY * (2**retry_count)
            logger.info(f"Retrying in {backoff_delay} seconds...")
            await asyncio.sleep(backoff_delay)
            return await establish_websocket_connection(uri, retry_count + 1)
        else:
            return None


async def send_message(ws: ClientConnection, message: dict[str, Any]) -> None:
    """Send a message to the WebSocket server."""
    message_json = json.dumps(message)
    await ws.send(message_json)
    logger.debug(f"Sent message: {json.dumps(message, indent=2)}")


async def process_chapter(
    websocket: ClientConnection,
    chapter_number: int,
    is_conclusion: bool = False,
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """Collect chapter content, choices and the state needed for the next choice."""
    logger.info(f"Processing chapter {chapter_number}")
    full_content, choices_data, state_data = await read_chapter(
        websocket,
        chapter_number,
        is_conclusion=is_conclusion,
    )
    chapter = state_data["current_chapter"]
    logger.info(
        "EVENT:CHAPTER_START",
        extra={
            "chapter_type": chapter["chapter_type"],
            "chapter_number": chapter_number,
            "chapter_id": state_data.get("current_chapter_id"),
            "run_id": run_id,
        },
    )
    question = chapter.get("question")
    if question:
        answers = question.get("answers", [])
        logger.info(
            "EVENT:LESSON_QUESTION",
            extra={
                "chapter_number": chapter_number,
                "question": question.get("question"),
                "topic": question.get("topic"),
                "subtopic": question.get("subtopic"),
                "answers": json.dumps([a.get("text") for a in answers]),
                "correct_answer": next(
                    (a.get("text") for a in answers if a.get("is_correct")), None
                ),
                "explanation": question.get("explanation", ""),
            },
        )
    if is_conclusion:
        stats = state_data.get("stats", {})
        logger.info(
            "EVENT:STORY_COMPLETE",
            extra={
                "total_lessons": stats.get("total_lessons", 0),
                "correct_answers": stats.get("correct_lesson_answers", 0),
                "success_rate": stats.get("completion_percentage", 0),
                "run_id": run_id,
                "final_state": json.dumps(state_data),
            },
        )
    else:
        logger.info(
            "EVENT:CHOICES_PRESENTED",
            extra={
                "chapter_number": chapter_number,
                "choices_count": len(choices_data),
                "choices": json.dumps(choices_data),
            },
        )
    content_length = len(full_content)

    # Log chapter completion
    logger.info(f"Chapter {chapter_number} content complete ({content_length} chars)")

    # Print for human readability
    print_separator(f"Chapter {chapter_number} Content")
    print(full_content[:500] + "..." if content_length > 500 else full_content)

    if choices_data:
        print_separator("Choices")
        for i, choice in enumerate(choices_data):
            print(f"  {i + 1}. {choice['text']} (ID: {choice['id']})")

    return full_content, choices_data, state_data


async def process_summary(websocket: ClientConnection) -> tuple[str, dict[str, Any]]:
    """Read the saved summary from the server's completion payload."""
    logger.info("Processing adventure summary")
    full_content, summary_state = await read_summary(websocket)
    logger.info(
        "EVENT:SUMMARY_COMPLETE",
        extra={
            "run_id": run_id,
            "chapter_summaries": summary_state.get("chapter_summaries", []),
        },
    )
    content_length = len(full_content)

    # Log summary completion
    logger.info(f"Summary content complete ({content_length} chars)")

    # Print for human readability
    print_separator("Summary Content")
    print(full_content[:500] + "..." if content_length > 500 else full_content)

    return full_content, summary_state


async def generate_all_chapters(story_category=None, lesson_topic=None):
    """Generate all chapters for a complete adventure.

    Args:
        story_category: Optional story category to use
        lesson_topic: Optional lesson topic to use

    Returns:
        The completed simulation state or None if the run failed
    """
    # Record start time for duration calculation
    start_time = time.time()

    # Load data and make random selections
    if story_category is None:
        story_category = get_random_story_category(load_story_data())

    if lesson_topic is None:
        lesson_topic = get_random_lesson_topic(load_lesson_data())

    # Log simulation start with complete metadata
    logger.info(
        "SIMULATION_RUN_START",
        extra={
            "run_id": run_id,
            "timestamp": timestamp,
            "story_category": story_category,
            "lesson_topic": lesson_topic,
            "story_length": STORY_LENGTH,
        },
    )

    print_separator("Story Configuration")
    print(f"Date: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Run ID: {run_id}")
    print(f"Log File: {log_filename}")
    print(f"Category: {story_category}")
    print(f"Topic: {lesson_topic}")
    print(f"Length: {STORY_LENGTH} chapters")
    print(
        f"WebSocket URI: ws://localhost:8000/ws/story/{urllib.parse.quote(story_category)}/{urllib.parse.quote(lesson_topic)}"
    )
    print("=" * 80)

    # Initialize state using ChapterManager
    chapter_manager = ChapterManager()
    adventure_state = chapter_manager.initialize_adventure_state(
        STORY_LENGTH, lesson_topic, story_category
    )

    state = SimulationState(**adventure_state.model_dump())

    websocket = None
    # Connect to WebSocket
    uri = f"ws://localhost:8000/ws/story/{urllib.parse.quote(story_category)}/{urllib.parse.quote(lesson_topic)}"

    try:
        websocket = await establish_websocket_connection(uri)
        if not websocket:
            logger.error("Failed to establish WebSocket connection")
            return None

        await send_message(
            websocket,
            {"state": adventure_state.model_dump(mode="json"), "choice": "start"},
        )

        for current_chapter in range(1, STORY_LENGTH + 1):
            # Process chapter content and choices
            is_conclusion = current_chapter == STORY_LENGTH
            chapter_content, choices, chapter_state = await process_chapter(
                websocket, current_chapter, is_conclusion
            )

            chapter_info = chapter_state["current_chapter"]
            chapter_type = ChapterType(chapter_info["chapter_type"])

            # Create chapter content object
            chapter_content_obj = ChapterContent(
                content=chapter_content,
                choices=[
                    StoryChoice(text=choice["text"], next_chapter=choice["id"])
                    for choice in choices
                ],
            )

            # Create chapter data object
            chapter_data = ChapterData(
                chapter_number=current_chapter,
                content=chapter_content,
                chapter_type=chapter_type,
                response=None,  # Will be set after choice is made
                chapter_content=chapter_content_obj,
                question=chapter_info.get("question"),
            )

            # Add chapter to state
            state.chapters.append(chapter_data)

            # If this is the conclusion chapter, we're done with chapters
            if is_conclusion:
                logger.info("Conclusion chapter processed")

                chapter_data.response = StoryResponse(chosen_path="reveal_summary", choice_text=" ")
                await send_message(
                    websocket, {"state": chapter_state, "choice": "reveal_summary"}
                )
                summary_content, summary_state = await process_summary(websocket)
                state.current_chapter_id = summary_state.get(
                    "current_chapter_id", chapter_state.get("current_chapter_id")
                )
                state.chapter_summaries = summary_state.get("chapter_summaries", [])
                state.planned_chapter_types = [ch.chapter_type for ch in state.chapters]
                state.current_storytelling_phase = ChapterManager.determine_story_phase(
                    current_chapter, STORY_LENGTH
                )
                summary_chapter = ChapterManager.create_summary_chapter(state)
                summary_chapter.content = summary_content
                summary_chapter.chapter_content.content = summary_content
                state.chapters.append(summary_chapter)
                break

            chosen_choice = random.choice(choices)
            response = StoryResponse(
                chosen_path=chosen_choice["id"], choice_text=chosen_choice["text"]
            )
            state.record_choice(current_chapter, response.choice_text, response.chosen_path)
            print_separator("Selected Choice")
            print(f"Selected: '{response.choice_text}' (ID: {response.chosen_path})")

            if chapter_type == ChapterType.LESSON and chapter_data.question:
                correct_answer = next(
                    answer["text"]
                    for answer in chapter_data.question["answers"]
                    if answer.get("is_correct")
                )
                chapter_data.response = LessonResponse(
                    question=chapter_data.question,
                    chosen_answer=response.choice_text,
                    is_correct=response.choice_text == correct_answer,
                )
                logger.info(
                    "EVENT:LESSON_ANSWER",
                    extra={
                        "chapter_number": current_chapter,
                        "is_correct": chapter_data.response.is_correct,
                        "selected_answer": response.choice_text,
                        "correct_answer": correct_answer,
                    },
                )
            else:
                chapter_data.response = response

            await send_message(
                websocket, {"state": chapter_state, "choice": response.model_dump()}
            )

        state_file = state.save_to_file()
    except Exception as error:
        logger.error(f"Error during chapter generation: {error}")
        return None

    finally:
        # Close WebSocket connection
        if websocket:
            try:
                await websocket.close()
            except Exception as e:
                logger.debug(f"Error during websocket cleanup: {e}")

    # Log simulation end with summary statistics
    logger.info(
        "SIMULATION_RUN_END",
        extra={
            "run_id": run_id,
            "timestamp": datetime.now().isoformat(),
            "story_category": story_category,
            "lesson_topic": lesson_topic,
            "story_length": STORY_LENGTH,
            "duration_seconds": time.time() - start_time,
            "chapters_generated": len(state.chapters),
            "state_file": state_file,
        },
    )

    logger.info(f"Simulation finished. Log file: {log_filename}")

    return state


if __name__ == "__main__":
    # Parse command-line arguments
    parser = argparse.ArgumentParser(description="Generate all chapters for a story")
    parser.add_argument("--category", type=str, help="Specify story category")
    parser.add_argument("--topic", type=str, help="Specify lesson topic")
    args = parser.parse_args()

    configure_logging()
    try:
        result = asyncio.run(generate_all_chapters(args.category, args.topic))
    except KeyboardInterrupt:
        logger.info("Simulation interrupted by user")
        sys.exit(130)
    sys.exit(0 if result is not None else 1)
