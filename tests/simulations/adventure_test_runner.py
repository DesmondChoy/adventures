"""
Adventure Test Runner

Automated testing script that simulates complete adventure playthroughs
by connecting to the existing WebSocket endpoint and making random choices.
Writes a log for the simulation analyzer.

Usage:
    python tests/simulations/adventure_test_runner.py [--runs N] [--category CATEGORY] [--topic TOPIC]
"""

import argparse
import asyncio
import json
import logging
import random
import sys
import time
import urllib.parse
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import websockets

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

# Import existing components
from app.data.lesson_loader import LessonLoader
from app.data.story_loader import StoryLoader
from tests.simulations.protocol import STORY_LENGTH, events, read_chapter, read_summary

# Constants
DEFAULT_RUNS = 1
DEFAULT_PORT = 8000


def run_succeeded(result: dict[str, Any]) -> bool:
    return (
        result["status"] == "story_complete"
        and result["summary_generated"]
        and not result["errors"]
    )


class AdventureTestRunner:
    """Automated adventure testing using existing WebSocket architecture."""
    
    def __init__(self, base_url: str = "localhost", port: int = DEFAULT_PORT):
        self.base_url = base_url
        self.port = port
        self.run_id = str(uuid.uuid4())[:8]
        self.timestamp = datetime.now().strftime("%Y-%m-%d_%H:%M")
        
        # Setup logging
        self.setup_logging()
        
        # Load available categories and topics
        self.story_categories = self.load_story_categories()
        self.lesson_topics = self.load_lesson_topics()
        
    def setup_logging(self):
        """Configure logging to capture all test output."""
        log_dir = Path("logs/simulations")
        log_dir.mkdir(parents=True, exist_ok=True)
        
        log_file = log_dir / f"adventure_test_{self.timestamp}_{self.run_id}.log"
        
        # Configure logging
        logging.basicConfig(
            level=logging.DEBUG,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler(log_file),
                logging.StreamHandler()
            ]
        )
        
        self.logger = logging.getLogger("adventure_test_runner")
        self.logger.info(f"Adventure Test Runner started - Run ID: {self.run_id}")
        self.logger.info(f"Logs saved to: {log_file}")
        
    def load_story_categories(self) -> List[str]:
        """Load available story categories using existing loader."""
        try:
            loader = StoryLoader()
            story_data = loader.load_all_stories()
            categories = list(story_data["story_categories"].keys())
            self.logger.info(f"Loaded {len(categories)} story categories: {categories}")
            return categories
        except Exception as e:
            self.logger.error(f"Failed to load story categories: {e}")
            return ["enchanted_forest_tales"]
    
    def load_lesson_topics(self) -> List[str]:
        """Load available lesson topics using existing loader."""
        try:
            loader = LessonLoader()
            lesson_df = loader.load_all_lessons()
            topics = lesson_df["topic"].unique().tolist()
            self.logger.info(f"Loaded {len(topics)} lesson topics: {topics}")
            return topics
        except Exception as e:
            self.logger.error(f"Failed to load lesson topics: {e}")
            return ["Singapore History"]
    
    def get_random_selection(self, category: Optional[str] = None, topic: Optional[str] = None):
        """Get random or specified category and topic."""
        selected_category = category or random.choice(self.story_categories)
        selected_topic = topic or random.choice(self.lesson_topics)
        return selected_category, selected_topic
    
    async def run_single_adventure(self, category: str, topic: str) -> Dict[str, Any]:
        """Run a complete adventure simulation and return results."""
        adventure_id = str(uuid.uuid4())[:8]
        client_uuid = str(uuid.uuid4())
        
        self.logger.info(f"Starting adventure {adventure_id}: {category} / {topic}")
        
        # Construct WebSocket URI with URL encoding
        encoded_category = urllib.parse.quote(category, safe='')
        encoded_topic = urllib.parse.quote(topic, safe='')
        uri = f"ws://{self.base_url}:{self.port}/ws/story/{encoded_category}/{encoded_topic}?client_uuid={client_uuid}"
        
        adventure_stats = {
            "adventure_id": adventure_id,
            "category": category,
            "topic": topic,
            "client_uuid": client_uuid,
            "start_time": time.time(),
            "status": "failed",
            "chapters_completed": 0,
            "choices_made": 0,
            "errors": [],
            "summary_generated": False
        }
        
        try:
            async with websockets.connect(uri, ping_timeout=None, close_timeout=10) as websocket:
                self.logger.info(f"WebSocket connected for adventure {adventure_id}")
                await self.wait_for_adventure_status(websocket, adventure_stats)
                await self.send_start_choice(websocket, adventure_stats)
                final_state = await self.process_adventure_chapters(websocket, adventure_stats)
                await self.generate_summary(websocket, adventure_stats, final_state)

            adventure_stats["status"] = "story_complete"
            self.logger.info(f"Adventure {adventure_id} completed successfully")
        except Exception as error:
            message = str(error) or type(error).__name__
            adventure_stats["errors"].append(message)
            self.logger.error(f"Adventure {adventure_id} failed: {message}")
        finally:
            adventure_stats["end_time"] = time.time()
            adventure_stats["duration"] = adventure_stats["end_time"] - adventure_stats["start_time"]

        return adventure_stats

    async def wait_for_adventure_status(self, websocket, stats: Dict[str, Any]):
        """Wait for initial adventure status message."""
        async for event in events(websocket, "adventure status", timeout=30):
            if isinstance(event, dict) and event["type"] == "adventure_status":
                self.logger.info(f"Adventure status: {event.get('status')}")
                return

    async def send_start_choice(self, websocket, stats: Dict[str, Any]):
        """Send the initial start choice."""
        # Import here to avoid circular imports
        from app.services.chapter_manager import ChapterManager
        
        # Generate proper chapter types for 10-chapter story
        planned_types = ChapterManager.determine_chapter_types(
            total_chapters=STORY_LENGTH,
            available_questions=3
        )
        # Convert ChapterType enums to strings for JSON serialization
        planned_types_str = [chapter_type.value for chapter_type in planned_types]
        
        start_message = {
            "state": {
                "current_chapter_id": "start",
                "story_length": STORY_LENGTH,
                "chapters": [],
                "planned_chapter_types": planned_types_str,
                "metadata": {}
            },
            "choice": "start"
        }
        
        await websocket.send(json.dumps(start_message))
        self.logger.info("Sent start choice")
    
    async def process_adventure_chapters(
        self, websocket, stats: dict[str, Any]
    ) -> dict[str, Any]:
        """Play each chapter and return the state for the summary request."""
        for number in range(1, STORY_LENGTH + 1):
            is_conclusion = number == STORY_LENGTH
            _, choices, state = await read_chapter(
                websocket, number, is_conclusion=is_conclusion
            )
            stats["chapters_completed"] = number
            self.logger.info(f"Chapter {number} completed")
            if is_conclusion:
                return state

            # Simulate reading time before the next choice.
            await asyncio.sleep(random.uniform(5, 15))
            await self.send_choice(websocket, state, random.choice(choices), stats)

    async def send_choice(self, websocket, state: Dict[str, Any], choice: Dict[str, Any], stats: Dict[str, Any]):
        """Send a choice selection to the server."""
        choice_message = {
            "state": state,
            "choice": {
                "chosen_path": choice["id"],
                "choice_text": choice["text"]
            }
        }
        
        await websocket.send(json.dumps(choice_message))
        stats["choices_made"] += 1
        self.logger.info(f"Made choice: {choice['text'][:50]}...")
    
    async def generate_summary(
        self, websocket, stats: dict[str, Any], state: dict[str, Any]
    ):
        """Request the summary and confirm both persistence and content."""
        await websocket.send(json.dumps({"state": state, "choice": "reveal_summary"}))
        self.logger.info("Requested adventure summary")
        await read_summary(websocket)
        stats["summary_generated"] = True
        self.logger.info("Summary generation completed")

    async def run_test_suite(self, num_runs: int, category: Optional[str] = None, topic: Optional[str] = None):
        """Run multiple adventure tests."""
        self.logger.info(f"Starting test suite: {num_runs} runs")
        
        results = []
        successful_runs = 0
        
        for i in range(num_runs):
            test_category, test_topic = self.get_random_selection(category, topic)
            
            self.logger.info(f"Test {i+1}/{num_runs}: {test_category} / {test_topic}")
            
            result = await self.run_single_adventure(test_category, test_topic)
            results.append(result)
            
            if run_succeeded(result):
                successful_runs += 1
            
            if i + 1 < num_runs:
                await asyncio.sleep(2)
        
        # Generate summary report
        self.generate_test_report(results, successful_runs, num_runs)
        
        return results
    
    def generate_test_report(self, results: List[Dict[str, Any]], successful: int, total: int):
        """Generate a summary report of test results."""
        self.logger.info("=" * 60)
        self.logger.info("TEST SUITE SUMMARY")
        self.logger.info("=" * 60)
        self.logger.info(f"Total runs: {total}")
        self.logger.info(f"Successful: {successful}")
        self.logger.info(f"Failed: {total - successful}")
        self.logger.info(f"Success rate: {(successful/total)*100:.1f}%")
        
        # Detailed statistics
        total_chapters = sum(r["chapters_completed"] for r in results)
        total_choices = sum(r["choices_made"] for r in results)
        summaries_generated = sum(1 for r in results if r["summary_generated"])
        
        self.logger.info(f"Total chapters generated: {total_chapters}")
        self.logger.info(f"Total choices made: {total_choices}")
        self.logger.info(f"Summaries generated: {summaries_generated}")
        
        # Error analysis
        all_errors = []
        for result in results:
            all_errors.extend(result["errors"])
        
        if all_errors:
            self.logger.info(f"Total errors encountered: {len(all_errors)}")
            unique_errors = list(set(all_errors))
            for error in unique_errors:
                count = all_errors.count(error)
                self.logger.info(f"  {error}: {count} occurrences")
        
        self.logger.info("=" * 60)

async def main() -> int:
    """Main entry point for adventure testing."""
    parser = argparse.ArgumentParser(description="Run automated adventure tests")
    parser.add_argument("--runs", type=int, default=DEFAULT_RUNS, help="Number of test runs")
    parser.add_argument("--category", type=str, help="Specific story category")
    parser.add_argument("--topic", type=str, help="Specific lesson topic")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Server port")
    parser.add_argument("--host", type=str, default="localhost", help="Server host")
    
    args = parser.parse_args()
    
    if args.runs < 1:
        parser.error("--runs must be positive")

    runner = AdventureTestRunner(base_url=args.host, port=args.port)
    try:
        results = await runner.run_test_suite(args.runs, args.category, args.topic)
        return 0 if len(results) == args.runs and all(map(run_succeeded, results)) else 1
    except KeyboardInterrupt:
        runner.logger.info("Test suite interrupted by user")
        return 130
    except Exception as error:
        runner.logger.error(f"Test suite failed: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
