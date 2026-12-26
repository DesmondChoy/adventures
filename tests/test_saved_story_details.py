"""Saved story details must survive a JSON round trip."""

import json
from copy import deepcopy

from app.services.adventure_state_manager import AdventureStateManager


async def test_fresh_adventure_round_trips_without_inventing_details() -> None:
    original = AdventureStateManager().initialize_state(
        story_length=10, story_category="clockwork_sky_city", lesson_topic="Astronomy"
    )
    payload = json.loads(original.model_dump_json())

    restored = await AdventureStateManager().reconstruct_state_from_storage(payload)

    assert restored is not None
    assert restored.model_dump(mode="json") == original.model_dump(mode="json")
    assert payload == original.model_dump(mode="json")


async def test_partial_details_keep_legacy_values_and_fill_only_required_keys() -> None:
    payload = AdventureStateManager().initialize_state(
        story_length=10, story_category="clockwork_sky_city", lesson_topic="Astronomy"
    ).model_dump(mode="json")
    payload["selected_narrative_elements"] = {"objects": "Compass"}
    payload["selected_sensory_details"] = {"sounds": "Chimes", "textures": "Silk"}
    before = deepcopy(payload)

    restored = await AdventureStateManager().reconstruct_state_from_storage(payload)

    assert restored is not None
    assert restored.selected_narrative_elements == {
        "settings": "Default Setting",
        "objects": "Compass",
    }
    assert restored.selected_sensory_details == {
        "visuals": "Default Visual",
        "sounds": "Chimes",
        "smells": "Default Smell",
        "textures": "Silk",
    }
    assert payload == before
