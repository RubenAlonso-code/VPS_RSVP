"""`create_app` composes the storage-backed services from settings — credentials included.

The live stack caught this as a 200 with a silently empty body: the export service was built
with an S3 endpoint and bucket but without the access/secret keys, so the download's `GetObject`
failed with an access denial *while streaming* — after the headers were already sent — and the
owner received an empty bundle instead of an error. The hermetic suite injects services directly,
so composition from settings was never pinned. These tests pin it for every service that talks
to object storage.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from app.adapters.memory.storage import InMemoryObjectStorage
from app.adapters.s3_storage import S3ObjectStorage
from app.main import create_app
from app.settings.config import get_settings

_ENV = {
    "DATABASE_URL": "sqlite://",  # composition only: no table is touched until a request
    "OBJECT_STORAGE_ENDPOINT": "http://garage:3900",
    "OBJECT_STORAGE_REGION": "local",
    "OBJECT_STORAGE_BUCKET": "rsvp-private",
    "OBJECT_STORAGE_ACCESS_KEY": "test-access-key",
    "OBJECT_STORAGE_SECRET_KEY": "test-secret-key",
}


@pytest.fixture()
def composed_app(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    for key, value in _ENV.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    try:
        yield create_app()
    finally:
        get_settings.cache_clear()


def _client_of(storage: InMemoryObjectStorage | S3ObjectStorage) -> object:
    assert isinstance(storage, S3ObjectStorage), f"expected the S3 adapter, got {type(storage).__name__}"
    return storage._client


def _credentials_of(client: object) -> tuple[object, object]:
    """The credentials the client signs with: botocore's Config does not expose them."""
    credentials = client._request_signer._credentials
    return credentials.access_key, credentials.secret_key


class TestStorageWiring:
    def test_export_service_gets_the_configured_credentials(self, composed_app: object) -> None:
        export_service = composed_app.state.export_service  # type: ignore[attr-defined]
        assert export_service is not None
        access_key, secret_key = _credentials_of(_client_of(export_service._storage))
        assert access_key == "test-access-key"
        assert secret_key == "test-secret-key"

    def test_deletion_service_gets_the_configured_credentials(self, composed_app: object) -> None:
        deletion_service = composed_app.state.deletion_service  # type: ignore[attr-defined]
        assert deletion_service is not None
        access_key, secret_key = _credentials_of(_client_of(deletion_service._storage))
        assert access_key == "test-access-key"
        assert secret_key == "test-secret-key"
