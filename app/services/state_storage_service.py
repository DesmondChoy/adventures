from datetime import datetime, timedelta
import logging
from typing import Dict, Any, Optional, List
from uuid import UUID
import os
from supabase import create_client, Client
from dotenv import load_dotenv

logger = logging.getLogger("story_app")


def has_final_chapter(chapters: object) -> bool:
    """A saved ending is a conclusion, optionally followed by its summary."""
    if not isinstance(chapters, list) or not chapters:
        return False

    def chapter_type(chapter: object) -> str:
        value = chapter.get("chapter_type") if isinstance(chapter, dict) else None
        return value.lower() if isinstance(value, str) else ""

    if chapter_type(chapters[-1]) == "summary":
        return len(chapters) >= 2 and chapter_type(chapters[-2]) == "conclusion"
    return chapter_type(chapters[-1]) == "conclusion"


def stored_snapshot(state_data: dict, is_complete: bool) -> dict:
    """Distinguish a checkpoint waiting for reveal from a completed import.

    Abandonment and expiry flip the row's is_complete flag without rewriting
    state_data. The checkpoint marker belongs only to this stored snapshot.
    """
    if not is_complete and has_final_chapter(state_data.get("chapters")):
        return {**state_data, "summary_pending": True}
    if "summary_pending" in state_data:
        return {key: value for key, value in state_data.items() if key != "summary_pending"}
    return state_data


class StateStorageService:
    """
    Service for storing and retrieving adventure state data using Supabase.

    Uses a singleton pattern so that ``Depends(StateStorageService)`` in
    FastAPI routers reuses the same Supabase client instead of creating a
    new connection on every request.
    """

    _instance: Optional["StateStorageService"] = None

    def __new__(cls):
        if cls._instance is not None:
            return cls._instance
        cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        """Initialize the Supabase client (skipped if already initialized)."""
        if hasattr(self, "supabase"):
            return  # Already initialized via singleton

        load_dotenv()  # Load environment variables from .env file
        supabase_url = os.getenv("SUPABASE_URL")
        supabase_key = os.getenv("SUPABASE_SERVICE_KEY")

        if not supabase_url or not supabase_key:
            logger.error("Supabase URL or key not found in environment variables")
            raise ValueError("Supabase URL or key not found in environment variables")

        self.supabase: Client = create_client(supabase_url, supabase_key)
        logger.info("Initialized StateStorageService with Supabase client")

    async def store_state(
        self,
        state_data: Dict[str, Any],
        adventure_id: Optional[str] = None,
        user_id: Optional[UUID] = None,  # Changed type hint to Optional[UUID]
        lesson_topic: Optional[str] = None,
        explicit_is_complete: Optional[bool] = None,  # New parameter
        new_adventure_id: Optional[str] = None,
    ) -> str:
        """
        Store adventure state data in Supabase and return the unique ID.
        If adventure_id is provided, updates the existing record (upsert).
        If not provided, creates a new record.

        Args:
            state_data: The complete adventure state data
            adventure_id: Optional ID of an existing adventure to update
            user_id: Optional user ID (as UUID object) for authenticated users
            new_adventure_id: Preallocated ID used to make creation retries
                idempotent. Ignored when updating an existing adventure.

        Returns:
            str: The UUID of the stored adventure
        """
        try:
            user_id_for_db = str(user_id) if user_id is not None else None

            # Extract key fields for dedicated columns
            story_category = None
            # Use passed lesson_topic if available, otherwise try extracting from metadata
            extracted_lesson_topic = lesson_topic
            if (
                not extracted_lesson_topic
                and "metadata" in state_data
                and "lesson_topic" in state_data["metadata"]
            ):
                extracted_lesson_topic = state_data["metadata"]["lesson_topic"]

            client_uuid = None  # Keep this for extraction, but don't save to column

            # Extract story_category from metadata or selected_narrative_elements
            if "metadata" in state_data and "story_category" in state_data["metadata"]:
                story_category = state_data["metadata"]["story_category"]

            # Extract client_uuid from metadata if available (for anonymous users)
            if "metadata" in state_data and "client_uuid" in state_data["metadata"]:
                client_uuid = state_data["metadata"]["client_uuid"]

            # Determine if adventure is complete based on chapters
            chapters = state_data.get("chapters", [])
            completed_chapter_count = len(chapters)

            # LOG DETAILED STATE INFO BEFORE SAVING
            logger.info(f"[STATE STORAGE] About to save state with {completed_chapter_count} chapters", extra={
                "adventure_id": adventure_id,
                "chapter_count": completed_chapter_count,
                "chapters_preview": [{"type": ch.get("chapter_type", "unknown"), "number": ch.get("chapter_number", "unknown")} for ch in chapters[:5]]
            })
            
            # Repeated STORY and LESSON chapter types are valid by design. Flag
            # duplicate chapter numbers instead; those actually corrupt ordering.
            chapter_numbers = [
                ch.get("chapter_number")
                for ch in chapters
                if ch.get("chapter_number") is not None
            ]
            number_counts = {}
            for ch_num in chapter_numbers:
                number_counts[ch_num] = number_counts.get(ch_num, 0) + 1

            duplicate_numbers = {
                k: v for k, v in number_counts.items() if v > 1
            }
            if duplicate_numbers:
                logger.warning(
                    f"[STATE CORRUPTION] Duplicate chapter numbers detected: {duplicate_numbers}",
                    extra={
                        "adventure_id": adventure_id,
                        "duplicate_numbers": duplicate_numbers,
                        "total_chapters": completed_chapter_count,
                    },
                )

            chapter_types = []
            for ch in chapters:
                raw_chapter_type = ch.get("chapter_type")
                if raw_chapter_type:
                    chapter_type_value = getattr(
                        raw_chapter_type, "value", raw_chapter_type
                    )
                    chapter_types.append(str(chapter_type_value).lower())
            summary_count = chapter_types.count("summary")
            if summary_count > 1:
                logger.warning(
                    f"[STATE CORRUPTION] Multiple SUMMARY chapters detected: {summary_count}",
                    extra={
                        "adventure_id": adventure_id,
                        "summary_count": summary_count,
                        "total_chapters": completed_chapter_count,
                    },
                )
            
            # Log chapter content status
            chapters_with_content = sum(1 for ch in chapters if ch.get("content"))
            chapters_without_content = completed_chapter_count - chapters_with_content
            if chapters_without_content > 0:
                logger.warning(f"[STATE STORAGE] {chapters_without_content} chapters missing content", extra={
                    "adventure_id": adventure_id,
                    "chapters_with_content": chapters_with_content,
                    "chapters_without_content": chapters_without_content
                })
            
            for i, ch in enumerate(chapters):
                ch_type = ch.get("chapter_type", "unknown")
                ch_num = ch.get("chapter_number", "unknown")
                has_content = bool(ch.get("content"))
                logger.info(f"[STATE STORAGE] Chapter {i+1}: type={ch_type}, number={ch_num}, has_content={has_content}", extra={
                    "adventure_id": adventure_id,
                    "chapter_index": i,
                    "chapter_type": ch_type,
                    "chapter_number": ch_num,
                    "has_content": has_content
                })

            # Determine is_complete status
            if explicit_is_complete is not None:
                is_complete = explicit_is_complete
                logger.info(f"[STATE STORAGE] Using explicit_is_complete value: {is_complete}")
            else:
                is_complete = has_final_chapter(chapters)

            state_data = stored_snapshot(state_data, is_complete)

            # Prepare the record for insertion/update
            record = {
                "user_id": user_id_for_db,  # Use stringified user_id
                "state_data": state_data,  # Supabase will handle JSON serialization
                "story_category": story_category,
                "lesson_topic": extracted_lesson_topic,  # Use the extracted/passed topic
                "is_complete": is_complete,
                "completed_chapter_count": completed_chapter_count,
                "client_uuid": client_uuid,  # Add the extracted client_uuid here
                "environment": os.getenv(
                    "APP_ENVIRONMENT", "unknown"
                ),  # Add environment
            }

            if adventure_id:
                # Prepare record for UPDATE - include client_uuid as well
                update_record = {
                    "state_data": state_data,
                    "is_complete": is_complete,
                    "completed_chapter_count": completed_chapter_count,
                    "client_uuid": client_uuid,  # Add client_uuid to update_record
                    # updated_at is handled by the trigger
                }
                if user_id_for_db is not None:
                    update_record["user_id"] = user_id_for_db

                logger.info(f"Updating existing adventure with ID: {adventure_id}")
                query = (
                    self.supabase.table("adventures")
                    .update(update_record)  # Use the specific update record
                    .eq("id", adventure_id)
                )

                # If user_id is present, enforce ownership at the query layer.
                if user_id_for_db is not None:
                    query = query.eq("user_id", user_id_for_db)

                response = query.select("id").execute()

                if not response.data or len(response.data) == 0:
                    logger.error(
                        f"Failed to update adventure {adventure_id}: No data returned from Supabase"
                    )
                    raise ValueError(f"Failed to update adventure {adventure_id}")

                logger.info(f"Updated adventure with ID: {adventure_id}")
                logger.info(
                    f"Updated state with {completed_chapter_count} chapters and {len(state_data.get('chapter_summaries', []))} summaries"
                )
                return adventure_id
            else:
                # Only a new playable adventure replaces the user's active game.
                if user_id and not is_complete:
                    abandon_success = await self._abandon_all_incomplete_adventures(
                        user_id
                    )
                    if not abandon_success:
                        # Log a warning but proceed with creating the new adventure.
                        # The alternative would be to raise an error and prevent new adventure creation,
                        # but that might be a worse UX if abandoning fails for some reason.
                        logger.warning(
                            f"store_state: Proceeding to create new adventure for user {user_id} despite failure to abandon previous ones."
                        )

                if new_adventure_id:
                    record["id"] = new_adventure_id
                    response = (
                        self.supabase.table("adventures")
                        .upsert(
                            record,
                            on_conflict="id",
                            default_to_null=False,
                        )
                        .select("id")
                        .execute()
                    )
                else:
                    response = (
                        self.supabase.table("adventures")
                        .insert(record)
                        .select("id")
                        .execute()
                    )

                # Extract the ID from the response
                if not response.data or len(response.data) == 0:
                    logger.error(
                        "Failed to store state: No data returned from Supabase"
                    )
                    raise ValueError(
                        "Failed to store state: No data returned from Supabase"
                    )

                adventure_id = new_adventure_id or response.data[0]["id"]
                logger.info(
                    f"Stored state with {completed_chapter_count} chapters and {len(state_data.get('chapter_summaries', []))} summaries"
                )

                return adventure_id

        except Exception as e:
            logger.error(f"store_state: Error storing state in Supabase: {str(e)}")
            raise

    async def get_state(self, state_id: str) -> Optional[Dict[str, Any]]:
        """
        Retrieve adventure state data from Supabase by ID.

        Args:
            state_id: The UUID of the stored adventure

        Returns:
            Optional[Dict[str, Any]]: The adventure state data or None if not found
        """
        try:
            logger.info(f"Attempting to retrieve state with ID: {state_id}")

            # Query Supabase for the record
            response = (
                self.supabase.table("adventures")
                .select("state_data")
                .eq("id", state_id)
                .maybe_single()
                .execute()
            )

            # Check if data was found
            if response is None or not response.data:
                logger.warning(f"State not found: {state_id}")
                return None

            # Extract the state_data field
            retrieved_state = response.data["state_data"]

            logger.info(f"Successfully retrieved state with ID: {state_id}")
            logger.info(
                f"Retrieved state with {len(retrieved_state.get('chapters', []))} chapters and {len(retrieved_state.get('chapter_summaries', []))} summaries"
            )

            return retrieved_state

        except Exception as e:
            logger.error(f"Error retrieving state from Supabase: {str(e)}")
            return None

    async def get_adventure_record(self, adventure_id: str) -> Optional[Dict[str, Any]]:
        """
        Retrieve an adventure record with ownership metadata.

        Args:
            adventure_id: Adventure UUID.

        Returns:
            Optional[Dict[str, Any]]: Record with ownership, completion status and state data if found.
        """
        try:
            response = (
                self.supabase.table("adventures")
                .select("id, user_id, client_uuid, is_complete, state_data")
                .eq("id", adventure_id)
                .maybe_single()
                .execute()
            )
            return response.data if response is not None and response.data else None
        except Exception as e:
            logger.error(
                f"get_adventure_record: Error retrieving adventure {adventure_id}: {str(e)}"
            )
            return None

    async def is_adventure_owned_by_user(self, adventure_id: str, user_id: UUID) -> bool:
        """
        Check whether a specific adventure belongs to a specific authenticated user.

        Args:
            adventure_id: Adventure UUID.
            user_id: Authenticated user UUID.

        Returns:
            bool: True if owned by the user, otherwise False.
        """
        try:
            response = (
                self.supabase.table("adventures")
                .select("id")
                .eq("id", adventure_id)
                .eq("user_id", str(user_id))
                .limit(1)
                .execute()
            )
            return bool(response.data)
        except Exception as e:
            logger.error(
                f"is_adventure_owned_by_user: Error checking ownership for adventure {adventure_id}, user {user_id}: {str(e)}"
            )
            return False

    async def get_active_adventure_id(
        self,
        client_uuid: Optional[str] = None,
        user_id: Optional[UUID] = None,
        story_category: Optional[str] = None,
        lesson_topic: Optional[str] = None,
    ) -> Optional[str]:
        """
        Find an active (incomplete) adventure that matches the specified story and lesson.
        Prioritizes user_id if provided, otherwise uses client_uuid.

        Args:
            client_uuid: Optional client's UUID.
            user_id: Optional user's UUID from authentication.
            story_category: Optional story category to match.
            lesson_topic: Optional lesson topic to match.

        Returns:
            Optional[str]: The adventure ID if found, None otherwise.
        """
        if not user_id and not client_uuid:
            logger.warning(
                "get_active_adventure_id called without user_id or client_uuid."
            )
            return None

        try:
            # Build base query
            query = (
                self.supabase.table("adventures")
                .select("id, updated_at, story_category, lesson_topic")
                .eq("is_complete", False)
                .order("updated_at", desc=True)
                .limit(1)
            )

            # Add story/lesson filters if provided
            if story_category:
                query = query.eq("story_category", story_category)
            if lesson_topic:
                query = query.eq("lesson_topic", lesson_topic)

            adventure_id_found = None

            if user_id:
                logger.info(
                    f"Looking for active adventure for user_id: {user_id}"
                    f"{f', story: {story_category}' if story_category else ''}"
                    f"{f', lesson: {lesson_topic}' if lesson_topic else ''}"
                )
                response_user = query.eq("user_id", str(user_id)).execute()
                if response_user.data and len(response_user.data) > 0:
                    adventure_id_found = response_user.data[0]["id"]
                    logger.info(
                        f"Found matching active adventure with ID: {adventure_id_found} for user_id: {user_id}"
                    )
                    return adventure_id_found
                else:
                    logger.info(
                        f"No matching active adventure found for user_id: {user_id}"
                        f"{f' with story: {story_category}' if story_category else ''}"
                        f"{f' and lesson: {lesson_topic}' if lesson_topic else ''}"
                    )

            # If not found by user_id (or user_id was not provided) and client_uuid is available, try client_uuid
            if not adventure_id_found and client_uuid:
                logger.info(
                    f"Looking for active adventure for client_uuid: {client_uuid}"
                    f"{f', story: {story_category}' if story_category else ''}"
                    f"{f', lesson: {lesson_topic}' if lesson_topic else ''}"
                    f" (user_id search failed or user_id not provided)"
                )
                response_client = query.eq("client_uuid", client_uuid).execute()
                if response_client.data and len(response_client.data) > 0:
                    adventure_id_found = response_client.data[0]["id"]
                    logger.info(
                        f"Found matching active adventure with ID: {adventure_id_found} for client_uuid: {client_uuid}"
                    )
                    return adventure_id_found
                else:
                    logger.info(
                        f"No matching active adventure found for client_uuid: {client_uuid}"
                        f"{f' with story: {story_category}' if story_category else ''}"
                        f"{f' and lesson: {lesson_topic}' if lesson_topic else ''}"
                    )

            if not adventure_id_found:
                logger.info(
                    f"No active adventure found for user_id: {user_id} or client_uuid: {client_uuid}"
                )

            return None  # Explicitly return None if no adventure is found by either identifier

        except Exception as e:
            logger.error(
                f"Error finding active adventure (user_id: {user_id}, client_uuid: {client_uuid}): {str(e)}"
            )
            return None

    async def get_user_current_adventure_for_resume(
        self, user_id: UUID
    ) -> Optional[Dict[str, Any]]:
        """
        Get the user's single incomplete adventure with all details needed for the resume modal
        and for reconstructing the WebSocket URL.

        Args:
            user_id: The UUID of the user.

        Returns:
            Optional[Dict[str, Any]]: A dictionary containing adventure details if an
                                     incomplete adventure is found, otherwise None.
                                     Includes: adventure_id, story_category, lesson_topic,
                                     completed_chapter_count, updated_at, and state_data.
        """
        try:
            response = (
                self.supabase.table("adventures")
                .select(
                    "id, story_category, lesson_topic, completed_chapter_count, updated_at, state_data"
                )
                .eq("user_id", str(user_id))
                .eq("is_complete", False)
                .order("updated_at", desc=True)
                .limit(1)
                .maybe_single()
                .execute()
            )

            if response is None or not response.data:
                return None

            adventure_data = response.data
            # The router will transform this into the Pydantic model AdventureResumeDetails
            # It will calculate current_chapter and total_chapters based on this data.
            # Key change: Return the full adventure_data dict as fetched.
            return adventure_data  # Return the raw dict

        except Exception as e:
            logger.error(
                f"get_user_current_adventure_for_resume: Error fetching current adventure for user_id {user_id}: {str(e)}"
            )
            return None

    async def get_all_user_incomplete_adventures(
        self, user_id: UUID
    ) -> List[Dict[str, Any]]:
        """
        Get ALL incomplete adventures for a user (not just the most recent one).
        Used for comprehensive abandonment logic.

        Args:
            user_id: The UUID of the user.

        Returns:
            List[Dict[str, Any]]: List of all incomplete adventures for the user.
        """
        try:
            response = (
                self.supabase.table("adventures")
                .select(
                    "id, story_category, lesson_topic, completed_chapter_count, updated_at"
                )
                .eq("user_id", str(user_id))
                .eq("is_complete", False)
                .order("updated_at", desc=True)
                .execute()
            )

            return response.data if response.data else []

        except Exception as e:
            logger.error(
                f"get_all_user_incomplete_adventures: Error fetching incomplete adventures for user_id {user_id}: {str(e)}"
            )
            return []

    async def abandon_adventure(self, adventure_id: str, user_id: UUID) -> bool:
        """
        Mark an adventure as abandoned (is_complete = True).
        Optionally, a 'completion_reason' could be set if the schema supports it.

        Args:
            adventure_id: The ID of the adventure to abandon.
            user_id: The UUID of the user who owns the adventure.

        Returns:
            bool: True if the adventure was successfully marked as abandoned, False otherwise.
        """
        try:
            # Consider adding a 'completion_reason' field to the table in a future migration
            # update_payload = {"is_complete": True, "completion_reason": "abandoned_by_user"}
            update_payload = {"is_complete": True}

            response = (
                self.supabase.table("adventures")
                .update(update_payload)
                .eq("id", adventure_id)
                .eq("user_id", str(user_id))  # Ensure user owns the adventure
                .eq("is_complete", False)  # Only abandon incomplete adventures
                .execute()
            )

            if response.data and len(response.data) > 0:
                return True
            else:
                # This could happen if the adventure doesn't exist, user doesn't own it, or it's already complete.
                logger.warning(
                    f"abandon_adventure: Failed to abandon adventure {adventure_id} for user {user_id}. "
                    f"Adventure may not exist, not belong to user, or already be complete. Response: {response}"
                )
                return False
        except Exception as e:
            logger.error(
                f"abandon_adventure: Error abandoning adventure {adventure_id} for user {user_id}: {str(e)}"
            )
            return False

    async def cleanup_expired_adventures(self) -> int:
        """
        Mark adventures older than 30 days as complete (is_complete = True).
        This replaces the previous `cleanup_expired` which deleted records.
        Optionally, a 'completion_reason' could be set.

        Returns:
            int: Number of expired records marked as complete.
        """
        try:
            expiration_time = datetime.now() - timedelta(days=30)
            logger.info(
                f"Cleaning up adventures not updated since {expiration_time.isoformat()}"
            )

            # Consider adding a 'completion_reason' field to the table in a future migration
            # update_payload = {"is_complete": True, "completion_reason": "expired_30_days"}
            update_payload = {"is_complete": True}

            response = (
                self.supabase.table("adventures")
                .update(update_payload)
                .lt("updated_at", expiration_time.isoformat())
                .eq("is_complete", False)  # Only target incomplete adventures
                .execute()
            )

            updated_count = len(response.data) if response.data else 0

            if updated_count > 0:
                logger.info(f"Marked {updated_count} expired adventures as complete.")
            else:
                logger.info("No expired adventures found to mark as complete.")
            return updated_count

        except Exception as e:
            logger.error(
                f"Error cleaning up expired adventures by marking as complete: {str(e)}"
            )
            return 0



    async def _abandon_all_incomplete_adventures(self, user_id: UUID) -> bool:
        """
        Internal helper to find and abandon ALL of a user's existing incomplete adventures.
        This replaces the old single-adventure abandonment logic.
        """
        # Get ALL incomplete adventures for this user
        incomplete_adventures = await self.get_all_user_incomplete_adventures(user_id)

        if not incomplete_adventures:
            return True  # No adventures to abandon, so proceed.

        # Abandon each incomplete adventure
        abandoned_count = 0
        failed_count = 0

        for adventure in incomplete_adventures:
            adventure_id = adventure["id"]
            abandoned_successfully = await self.abandon_adventure(adventure_id, user_id)
            if abandoned_successfully:
                abandoned_count += 1
            else:
                failed_count += 1
                logger.warning(
                    f"_abandon_all_incomplete_adventures: Failed to abandon adventure {adventure_id} for user {user_id}"
                )

        logger.info(
            f"_abandon_all_incomplete_adventures: Summary for user {user_id}: {abandoned_count} abandoned, {failed_count} failed"
        )

        # Return True if we abandoned at least some adventures, or if there were none to abandon
        return failed_count == 0

    async def get_active_adventure_by_client_uuid(
        self, client_uuid: str
    ) -> Optional[Dict[str, Any]]:
        """
        Get the active (incomplete) adventure for a given client_uuid.
        Returns details needed for the resume modal.

        Args:
            client_uuid: The client's UUID.

        Returns:
            Optional[Dict[str, Any]]: A dictionary containing adventure details if an
                                     incomplete adventure is found, otherwise None.
                                     Includes: adventure_id, story_category, lesson_topic,
                                     completed_chapter_count, updated_at, and state_data.
        """
        try:
            response = (
                self.supabase.table("adventures")
                .select(
                    "id, story_category, lesson_topic, completed_chapter_count, updated_at, state_data"
                )
                .eq("client_uuid", client_uuid)
                .eq("is_complete", False)
                .order("updated_at", desc=True)
                .limit(1)
                .maybe_single()  # Expects at most one row
                .execute()
            )

            if response is None or not response.data:
                return None

            adventure_data = response.data
            return adventure_data

        except Exception as e:
            logger.error(
                f"get_active_adventure_by_client_uuid: Error fetching current adventure for client_uuid {client_uuid}: {str(e)}"
            )
            return None

    async def get_active_adventure_by_client_uuid_for_user(
        self, client_uuid: str, user_id: UUID
    ) -> Optional[Dict[str, Any]]:
        """
        Get the active adventure for a client_uuid scoped to an authenticated user.

        Args:
            client_uuid: Client UUID from frontend storage.
            user_id: Authenticated user UUID.

        Returns:
            Optional[Dict[str, Any]]: Adventure data if found, otherwise None.
        """
        try:
            response = (
                self.supabase.table("adventures")
                .select(
                    "id, story_category, lesson_topic, completed_chapter_count, updated_at, state_data"
                )
                .eq("client_uuid", client_uuid)
                .eq("user_id", str(user_id))
                .eq("is_complete", False)
                .order("updated_at", desc=True)
                .limit(1)
                .maybe_single()
                .execute()
            )

            if response is None or not response.data:
                return None
            return response.data
        except Exception as e:
            logger.error(
                f"get_active_adventure_by_client_uuid_for_user: Error fetching adventure for client_uuid {client_uuid}, user {user_id}: {str(e)}"
            )
            return None
