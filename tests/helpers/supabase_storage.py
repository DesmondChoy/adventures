"""Run the actual Supabase client over an isolated HTTP transport."""

from contextlib import contextmanager

import httpx
from supabase.lib.client_options import SyncClientOptions

from app.services.state_storage_service import StateStorageService
from supabase import create_client


def storage_for(http_client: httpx.Client) -> StateStorageService:
    storage = object.__new__(StateStorageService)
    storage.supabase = create_client(
        "https://storage-test.invalid",
        "sb_secret_test-only",
        options=SyncClientOptions(
            httpx_client=http_client, persist_session=False, auto_refresh_token=False
        ),
    )
    return storage


@contextmanager
def mock_storage(handle):
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        yield storage_for(client)
