"""
Generate chapter summaries for all ten chapters of a Learning Odyssey adventure.

This script extracts chapter content from simulation state JSON files and generates
consistent summaries for all chapters using the same prompt template and approach.
By default, it only prints the summaries to the console and does not save JSON files.

The script can also generate React-compatible JSON data for use with the Adventure
Summary component, including chapter titles, educational questions, and statistics.

Usage:
    python tests/simulations/generate_chapter_summaries.py --react-json [--react-output OUTPUT_FILE]
"""

import asyncio
import json
import logging
import os
import re
import sys
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

# Add project root to path for imports
script_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.abspath(os.path.join(script_dir, "../.."))
sys.path.insert(0, project_root)

# Import necessary components
from app.models.story import ChapterType  # noqa: E402
from app.services.llm.base import BaseLLMService  # noqa: E402
from app.services.llm.factory import LLMServiceFactory  # noqa: E402
from app.services.llm.prompt_templates import SUMMARY_CHAPTER_PROMPT  # noqa: E402
from app.services.summary.question_processor import QuestionProcessor  # noqa: E402
from app.utils.case_conversion import snake_to_camel_dict  # noqa: E402

# Configure logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("chapter_summary_generator")

_llm_service: Optional[BaseLLMService] = None


def get_llm_service() -> BaseLLMService:
    """Create the summary client only when generation reaches the LLM."""
    global _llm_service
    if _llm_service is None:
        _llm_service = LLMServiceFactory.create_for_use_case("chapter_summaries")
    return _llm_service


class ChapterContentError(Exception):
    """Error raised when chapter content cannot be found."""

    pass


def parse_title_and_summary(response_text: str) -> Tuple[str, str]:
    """Parse the response text to extract the title and summary.

    Args:
        response_text: The response text from the LLM

    Returns:
        A tuple containing the title and summary
    """
    title = ""
    summary = ""

    # Split by section headers
    sections = response_text.split("# ")

    # Extract title and summary
    for section in sections:
        if section.startswith("CHAPTER TITLE"):
            title = section.replace("CHAPTER TITLE", "").strip()
        elif section.startswith("CHAPTER SUMMARY"):
            summary = section.replace("CHAPTER SUMMARY", "").strip()

    # If we couldn't extract a title, use a default
    if not title:
        title = "Adventure Chapter"
        logger.warning("Could not extract title from response, using default")

    # If we couldn't extract a summary, use the whole response
    if not summary:
        summary = response_text
        logger.warning("Could not extract summary from response, using full response")

    return title, summary


async def generate_chapter_summary(
    chapter_content: str, chosen_choice: str, choice_context: str, max_retries: int = 3
) -> Dict[str, str]:
    """Generate a title and concise summary of the chapter content using the LLM service.

    This function is used consistently for ALL chapters, regardless of type.
    It first tries a direct API call, then falls back to streaming if that fails.
    The response is parsed to extract both the title and summary.

    Args:
        chapter_content: The full text of the chapter
        chosen_choice: The text of the choice made at the end of the chapter
        choice_context: Additional context about the choice
        max_retries: Maximum number of retry attempts for each approach

    Returns:
        A dictionary containing the title and summary of the chapter

    Raises:
        Exception: If summary generation fails for any reason
    """
    # Create a custom prompt for the chapter summary using the template
    custom_prompt = SUMMARY_CHAPTER_PROMPT.format(
        chapter_content=chapter_content,
        chosen_choice=chosen_choice,
        choice_context=choice_context,
    )

    logger.debug(f"Generating summary with prompt: {custom_prompt[:100]}...")

    # Try direct API call first (non-streaming) for Gemini
    for retry in range(max_retries):
        try:
            logger.info(
                f"Attempting direct API call (attempt {retry + 1}/{max_retries})"
            )
            from google import generativeai as genai

            from app.services.llm.providers import ModelConfig

            # Initialize the model with system prompt
            model = genai.GenerativeModel(
                model_name=ModelConfig.GEMINI_FLASH_LITE_MODEL,
                system_instruction="You are a helpful assistant that follows instructions precisely.",
            )

            # Generate content without streaming
            response = model.generate_content(custom_prompt)

            # Extract the text directly
            response_text = response.text.strip()

            # Strict error handling - no fallbacks
            if not response_text:
                logger.warning(
                    f"Empty response from direct API call (attempt {retry + 1}/{max_retries})"
                )
                if retry < max_retries - 1:
                    await asyncio.sleep(2**retry)  # Exponential backoff
                    continue
                else:
                    logger.warning(
                        "All direct API call attempts failed, trying streaming approach"
                    )
                    break  # Try streaming approach

            # Parse the response to extract title and summary
            title, summary = parse_title_and_summary(response_text)

            logger.info(
                f"Generated title and summary using direct API call (title: {len(title)} chars, summary: {len(summary)} chars)"
            )
            return {"title": title, "summary": summary}

        except Exception as e:
            logger.warning(
                f"Direct API call failed (attempt {retry + 1}/{max_retries}): {e}"
            )
            if retry < max_retries - 1:
                await asyncio.sleep(2**retry)  # Exponential backoff
                continue
            else:
                logger.warning(
                    "All direct API call attempts failed, trying streaming approach"
                )
                break  # Try streaming approach

    # Fall back to streaming approach
    llm_service = get_llm_service()
    for retry in range(max_retries):
        try:
            logger.info(
                f"Attempting streaming approach (attempt {retry + 1}/{max_retries})"
            )
            chunks = []
            response_generator = llm_service.generate_with_prompt(
                system_prompt="You are a helpful assistant that follows instructions precisely.",
                user_prompt=custom_prompt,
            )
            async for chunk in response_generator:
                chunks.append(chunk)

            response_text = "".join(chunks).strip()

            # Strict error handling - no fallbacks
            if not response_text:
                logger.warning(
                    f"Empty response from streaming approach (attempt {retry + 1}/{max_retries})"
                )
                if retry < max_retries - 1:
                    await asyncio.sleep(2**retry)  # Exponential backoff
                    continue
                else:
                    raise Exception(
                        "Summary generation failed: Empty response from all LLM approaches"
                    )

            # Parse the response to extract title and summary
            title, summary = parse_title_and_summary(response_text)

            logger.info(
                f"Generated title and summary using streaming approach (title: {len(title)} chars, summary: {len(summary)} chars)"
            )
            return {"title": title, "summary": summary}

        except Exception as e:
            logger.warning(
                f"Streaming approach failed (attempt {retry + 1}/{max_retries}): {e}"
            )
            if retry < max_retries - 1:
                await asyncio.sleep(2**retry)  # Exponential backoff
                continue
            else:
                raise Exception(f"Summary generation failed after all retries: {e}")


def _mapping(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _simulation_metadata(state: dict) -> dict:
    return _mapping(state.get("simulation_metadata")) or _mapping(
        _mapping(state.get("metadata")).get("simulation_metadata")
    )


def _records(value: Any) -> list[dict]:
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def _story_chapters(state: dict) -> list[dict]:
    """Exclude SUMMARY and malformed records from both the recap list and count."""
    chapters = []
    for chapter in _records(state.get("chapters")):
        try:
            chapter_type = ChapterType(chapter.get("chapter_type"))
        except ValueError:
            continue
        if chapter_type != ChapterType.SUMMARY:
            chapters.append(chapter)
    return chapters


def _recorded_choice(metadata: dict, chapter_number: int) -> str | None:
    for choice in _records(metadata.get("random_choices")):
        text = choice.get("choice_text")
        if (
            choice.get("chapter_number") == chapter_number
            and isinstance(text, str)
            and text.strip()
        ):
            return text
    return None


async def load_chapter_content(chapter_number: int, state_file: str) -> Dict[str, Any]:
    """Load chapter content from a simulation state JSON file with strict error handling.

    Args:
        chapter_number: The chapter number to load content for
        state_file: Path to the simulation state JSON file

    Returns:
        Dictionary containing chapter content and metadata

    Raises:
        ChapterContentError: If chapter content cannot be found
        FileNotFoundError: If the state file doesn't exist
    """
    if not os.path.exists(state_file):
        raise FileNotFoundError(f"State file not found: {state_file}")

    # Load the entire state file
    with open(state_file, "r") as f:
        state_data = json.load(f)

    # Find the chapter with the matching chapter_number
    chapter_data = None
    for chapter in _story_chapters(state_data):
        if chapter.get("chapter_number") == chapter_number:
            chapter_data = chapter
            break

    # If chapter not found, raise error
    if not chapter_data:
        raise ChapterContentError(
            f"Content for Chapter {chapter_number} not found in state file"
        )

    # Extract content and chapter_type
    chapter_content = chapter_data.get("content")
    chapter_type = chapter_data.get("chapter_type")

    metadata = _simulation_metadata(state_data)
    chosen_choice = _recorded_choice(metadata, chapter_number) or "No choice recorded"

    # For CONCLUSION chapter (10), there's no choice, so use a standard placeholder
    # This ensures consistent parameters to generate_chapter_summary for all chapters
    if chapter_number == 10 and chosen_choice == "No choice recorded":
        chosen_choice = "End of story"

    return {
        "content": chapter_content,
        "chapter_type": chapter_type,
        "choice": chosen_choice,
    }


async def generate_all_chapter_summaries(
    state_file: str,
    output_file: str = "chapter_summaries.json",
    skip_json: bool = True,
    compact_output: bool = False,
    delay_between_chapters: float = 2.0,  # New parameter for delay between API calls
):
    """Generate summaries for all ten chapters and save to a file.

    Uses the EXACT SAME approach for ALL chapters with NO exceptions.

    Args:
        state_file: Path to the simulation state JSON file
        output_file: Path to save the generated summaries
        skip_json: If True, skip saving to JSON file (default: True)
        compact_output: If True, use compact output format
        delay_between_chapters: Delay in seconds between processing chapters (default: 2.0)

    Raises:
        FileNotFoundError: If the state file doesn't exist
        ChapterContentError: If content for any chapter is missing
        Exception: If summary generation fails
    """
    summaries = []

    # Validate state file exists
    if not os.path.exists(state_file):
        raise FileNotFoundError(f"State file not found: {state_file}")

    # Generate summaries for all 10 chapters
    for chapter_number in range(1, 11):
        try:
            logger.info(f"Processing Chapter {chapter_number}")

            # Load chapter content - may raise ChapterContentError
            chapter_data = await load_chapter_content(chapter_number, state_file)

            # Determine choice context (empty string by default)
            # This is the ONLY parameter that might vary, and it's based on data from the log
            choice_context = ""

            # Generate summary using the SAME function for ALL chapters
            result = await generate_chapter_summary(
                chapter_data["content"], chapter_data["choice"], choice_context
            )

            # Store the summary
            summaries.append(
                {
                    "chapter_number": chapter_number,
                    "chapter_type": chapter_data["chapter_type"],
                    "title": result["title"],
                    "summary": result["summary"],
                }
            )

            logger.info(f"Generated summary for Chapter {chapter_number}")

            # Add a delay between chapters to avoid overwhelming the API
            if chapter_number < 10:  # No need to delay after the last chapter
                logger.info(
                    f"Pausing for {delay_between_chapters} seconds before next chapter..."
                )
                await asyncio.sleep(delay_between_chapters)
        except ChapterContentError as e:
            # Log the error but continue processing other chapters
            logger.warning(f"Skipping Chapter {chapter_number}: {e}")
            continue

    # Save summaries to file (unless skip_json is True)
    if not skip_json:
        with open(output_file, "w") as f:
            json.dump(summaries, f, indent=2)
        logger.info(f"Saved {len(summaries)} chapter summaries to {output_file}")

    # Print summaries
    if compact_output:
        # Compact output format - single paragraph per chapter
        logger.info("CHAPTER SUMMARIES (COMPACT FORMAT)")
        for summary_data in summaries:
            logger.info(
                f"CHAPTER {summary_data['chapter_number']} ({summary_data['chapter_type']}): {summary_data['title']}"
            )
            logger.info(f"{summary_data['summary']}")
            # Also print to console for user visibility
            print(
                f"\nCHAPTER {summary_data['chapter_number']} ({summary_data['chapter_type']}): {summary_data['title']}"
            )
            print(f"{summary_data['summary']}")
    else:
        # Standard output format
        logger.info("CHAPTER SUMMARIES (STANDARD FORMAT)")
        for summary_data in summaries:
            logger.info(
                f"Chapter {summary_data['chapter_number']} ({summary_data['chapter_type']}): {summary_data['title']}"
            )
            logger.info(f"{summary_data['summary']}")

            # Also print to console for user visibility
            print("\n" + "=" * 80)
            print(
                f"Chapter {summary_data['chapter_number']} ({summary_data['chapter_type']})"
            )
            print("=" * 80 + "\n")
            print(f"Title: {summary_data['title']}")
            print(summary_data["summary"])
            print("-" * 40)

    return summaries


def extract_educational_questions(state_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Recover graded answers in chapter order, using older simulation logs as needed."""
    metadata = _simulation_metadata(state_data)
    saved = _records(state_data.get("lesson_questions"))
    events = _records(metadata.get("log_events"))
    questions = {}

    def record(data: dict) -> bool:
        normalized = QuestionProcessor.normalize_question(data)
        if normalized is None:
            return False
        questions.setdefault(normalized["question"], snake_to_camel_dict(normalized))
        return True

    for chapter in _story_chapters(state_data):
        if ChapterType(chapter["chapter_type"]) != ChapterType.LESSON:
            continue

        response = _mapping(chapter.get("response"))
        question = _mapping(chapter.get("question")) or _mapping(
            response.get("question")
        )
        text = question.get("question")
        matching = [row for row in saved if row.get("question") == text]
        if any(record({**question, **row}) for row in matching):
            continue

        # Older exports can store the answer key only in lesson_questions.
        if matching:
            question = {**matching[0], **question}

        # LessonResponse.question contains the entire question, not just its text.
        if record({**question, **response, "question": text}):
            continue

        number = chapter.get("chapter_number")
        if not isinstance(number, int) or number < 1:
            continue
        choice = _recorded_choice(metadata, number)
        if choice and record({**question, "chosen_answer": choice}):
            continue

        chapter_events = {
            event.get("event"): event
            for event in events
            if event.get("chapter_number") == number
            and event.get("event") in ("LESSON_QUESTION", "LESSON_ANSWER")
        }
        if "LESSON_QUESTION" in chapter_events and "LESSON_ANSWER" in chapter_events:
            record(
                {**chapter_events["LESSON_QUESTION"], **chapter_events["LESSON_ANSWER"]}
            )

    # A saved answer can outlive its chapter in a partial export.
    for row in saved:
        record(row)
    for row in _records(metadata.get("lesson_questions")):
        record(row)
    return list(questions.values())


def calculate_summary_statistics(
    state_data: dict[str, Any], questions: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Count recorded chapters and the same graded answers displayed in the preview."""
    if questions is None:
        questions = extract_educational_questions(state_data)

    return {
        "chaptersCompleted": len(_story_chapters(state_data)),
        "questionsAnswered": len(questions),
        "timeSpent": "-- mins",
        "correctAnswers": sum(q["isCorrect"] for q in questions),
    }


async def generate_react_summary_data(
    state_file: str,
    output_file: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate summary data formatted for the React AdventureSummary component.

    Args:
        state_file: Path to the simulation state JSON file
        output_file: Optional path to save the generated JSON data. If None, data is not saved to a file.

    Returns:
        The formatted summary data
    """
    # First, generate the chapter summaries using the original function
    summaries = await generate_all_chapter_summaries(
        state_file,
        skip_json=True,  # Don't save the original format JSON
        compact_output=False,
    )

    # Load the complete state data to extract additional information
    with open(state_file, "r") as f:
        state_data = json.load(f)

    # Format chapter summaries for React
    chapter_summaries = []
    for summary_data in summaries:
        chapter_number = summary_data["chapter_number"]
        chapter_type = summary_data["chapter_type"]
        title = summary_data["title"]
        summary_text = summary_data["summary"]

        # Add to formatted summaries
        chapter_summaries.append(
            {
                "number": chapter_number,
                "title": title,
                "summary": summary_text,
                "chapterType": chapter_type.lower(),
            }
        )

    # Extract educational questions
    educational_questions = extract_educational_questions(state_data)

    statistics = calculate_summary_statistics(state_data, educational_questions)

    logger.info(f"Generated statistics: {statistics}")

    # Create the complete data structure
    react_data = {
        "chapterSummaries": chapter_summaries,
        "educationalQuestions": educational_questions,
        "statistics": statistics,
    }

    # Save to file if output_file is provided
    if output_file:
        with open(output_file, "w") as f:
            json.dump(react_data, f, indent=2)
        logger.info(f"Saved React-compatible summary data to {output_file}")
    else:
        logger.info("React-compatible summary data generated but not saved to file")

    return react_data


def find_latest_simulation_state():
    """Find the latest timestamp simulation state JSON file.

    Returns:
        str: Path to the latest simulation state file, or None if no state files found.
    """
    # Path to simulation logs directory
    logs_dir = "logs/simulations"

    # Check if the directory exists
    if not os.path.exists(logs_dir):
        logger.warning(f"Simulation logs directory not found: {logs_dir}")
        return None

    # Pattern for simulation state files
    import glob

    pattern = os.path.join(logs_dir, "simulation_state_*.json")

    # Find all simulation state files
    state_files = glob.glob(pattern)

    if not state_files:
        logger.warning(f"No simulation state files found in {logs_dir}")
        return None

    # Extract timestamp from filename and sort by timestamp
    timestamp_pattern = re.compile(
        r"simulation_state_(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})_"
    )

    # Create a list of (file_path, timestamp) tuples
    timestamped_files = []
    for file_path in state_files:
        filename = os.path.basename(file_path)
        match = timestamp_pattern.search(filename)
        if match:
            timestamp_str = match.group(1)
            try:
                # Parse timestamp string to datetime object
                timestamp = datetime.strptime(timestamp_str, "%Y-%m-%d_%H-%M-%S")
                timestamped_files.append((file_path, timestamp))
            except ValueError:
                logger.warning(f"Failed to parse timestamp from filename: {filename}")

    if not timestamped_files:
        logger.warning("No valid timestamped simulation state files found")
        return None

    # Sort by timestamp (newest first)
    timestamped_files.sort(key=lambda x: x[1], reverse=True)

    # Get the latest state file
    latest_state_file = timestamped_files[0][0]
    logger.info(
        f"Found latest simulation state file: {os.path.basename(latest_state_file)}"
    )

    return latest_state_file


if __name__ == "__main__":
    import argparse

    # Set up command line arguments
    parser = argparse.ArgumentParser(
        description="Generate chapter summaries from simulation state file"
    )
    parser.add_argument(
        "state_file",
        nargs="?",
        help="Path to simulation state file (optional, will use latest if not provided)",
    )
    parser.add_argument(
        "--output", default="chapter_summaries.json", help="Output file path"
    )
    parser.add_argument(
        "--save-json",
        action="store_true",
        help="Save summaries to JSON file (default: no JSON)",
    )
    parser.add_argument(
        "--compact", action="store_true", help="Use compact output format"
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=2.0,
        help="Delay in seconds between processing chapters (default: 2.0)",
    )
    parser.add_argument(
        "--react-json",
        action="store_true",
        help="Generate JSON formatted for React components",
    )
    parser.add_argument(
        "--react-output",
        help="Output file path for React JSON (only used with --react-json)",
    )
    args = parser.parse_args()

    state_file = args.state_file

    # If no state file specified, find the latest one
    if not state_file:
        state_file = find_latest_simulation_state()
        if not state_file:
            logger.error(
                "No simulation state files found. Please run a simulation first or specify a state file path."
            )
            print(
                "ERROR: No simulation state files found. Please run a simulation first or specify a state file path."
            )
            sys.exit(1)
        logger.info(
            f"Using latest simulation state file: {os.path.basename(state_file)}"
        )
        print(f"Using latest simulation state file: {os.path.basename(state_file)}")

    try:
        if args.react_json and args.react_output:
            # Generate React-compatible JSON only if both flags are provided
            react_data = asyncio.run(
                generate_react_summary_data(
                    state_file,
                    args.react_output,
                )
            )
            logger.info(
                f"Generated React-compatible summary data with {len(react_data['chapterSummaries'])} chapters"
            )
            print(
                f"Successfully generated React-compatible summary data with {len(react_data['chapterSummaries'])} chapters"
            )
        elif args.react_json:
            # Generate React-compatible JSON but don't save to file
            react_data = asyncio.run(
                generate_react_summary_data(
                    state_file,
                    None,  # Don't save to file
                )
            )
            logger.info(
                f"Generated React-compatible summary data with {len(react_data['chapterSummaries'])} chapters (not saved to file)"
            )
            print(
                f"Successfully generated React-compatible summary data with {len(react_data['chapterSummaries'])} chapters (not saved to file)"
            )
        else:
            # Run the original function
            summaries = asyncio.run(
                generate_all_chapter_summaries(
                    state_file,
                    args.output,
                    skip_json=not args.save_json,
                    compact_output=args.compact,
                    delay_between_chapters=args.delay,  # Pass the delay parameter
                )
            )

            # Check if any summaries were generated
            if not summaries:
                logger.warning("No chapter summaries were generated.")
                print("WARNING: No chapter summaries were generated.")
                sys.exit(2)

    except FileNotFoundError as e:
        logger.error(f"File not found: {e}")
        print(f"ERROR: {e}")
        sys.exit(1)
    except Exception as e:
        logger.error(f"Unexpected error: {e}", exc_info=True)
        print(f"ERROR: Unexpected error: {e}")
        # Print more detailed error information for debugging
        import traceback

        print("\nDetailed error information:")
        traceback.print_exc()
        sys.exit(3)
