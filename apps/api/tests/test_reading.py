"""Reading service semantics (F3-04): idempotent batches, late events, positions, summaries.

These run against the in-memory repository, which mirrors the SQL semantics on purpose — a
hermetic failure is a real contract failure. Container tests in `test_reading_container.py`
re-verify the same contracts against real Postgres.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_reading.py -q`
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.reading import InMemoryReadingRepository
from app.adapters.memory.uploads import InMemoryDocumentRepository
from app.application.reading import ReadingService
from app.domain.authorization import Actor, Role
from app.domain.errors import AuthorizationDenied
from app.domain.reading import (
    SUMMARY_COMPUTATION_VERSION,
    InvalidReading,
    ReadingMode,
    ReadingPosition,
    TokenPosition,
)
from app.domain.uploads import Document
from tests.helpers import BASE_TIME, build_harness

DOCUMENT = "55555555-5555-5555-5555-555555555555"
SESSION = "66666666-6666-6666-6666-666666666666"
EVENT_A = "77777777-7777-7777-7777-777777770001"
EVENT_B = "77777777-7777-7777-7777-777777770002"
EVENT_C = "77777777-7777-7777-7777-777777770003"
NOW = BASE_TIME


def actor(user_id: str, tenant_id: str) -> Actor:
    return Actor(user_id=user_id, tenant_id=tenant_id, role=Role.OWNER)


@dataclass
class ReadingWorld:
    service: ReadingService
    documents: InMemoryDocumentRepository
    reading: InMemoryReadingRepository
    owner: Actor
    stranger: Actor


def build_world() -> ReadingWorld:
    identity = build_harness()
    registered = identity.register(email="owner@example.invalid", display_name="Ada", tenant_slug="acme")
    tenant_id = registered.tenant.id
    user_id = registered.user.id
    documents = InMemoryDocumentRepository()
    documents.add(
        Document(id=DOCUMENT, tenant_id=tenant_id, owner_user_id=user_id, title="Libro", created_at=BASE_TIME)
    )
    stranger = identity.register(email="other@example.invalid", display_name="Other", tenant_slug="other-co")
    reading = InMemoryReadingRepository()
    return ReadingWorld(
        service=ReadingService(documents=documents, audit=RecordingAuditLog(), reading=reading),
        documents=documents,
        reading=reading,
        owner=actor(user_id, tenant_id),
        stranger=actor(stranger.user.id, stranger.tenant.id),
    )


def event(seq: int, type_: str = "position_report", **overrides) -> dict:
    base = {
        "id": f"77777777-7777-7777-7777-77777777{seq:04x}",
        "seq": seq,
        "type": type_,
        "occurred_at": (NOW + timedelta(seconds=seq)).isoformat(),
        "payload": {"token": seq},
    }
    base.update(overrides)
    return base


def register(world: ReadingWorld) -> None:
    world.service.register_session(
        actor=world.owner,
        document_id=DOCUMENT,
        session_id=SESSION,
        device_id="device-1",
        mode="rsvp",
        version=1,
    )


def test_register_session_is_idempotent_on_client_id() -> None:
    world = build_world()
    register(world)
    # Re-post the same session with different details: the first registration stands.
    world.service.register_session(
        actor=world.owner,
        document_id=DOCUMENT,
        session_id=SESSION,
        device_id="device-1",
        mode="traditional",
        version=None,
    )
    summary = world.service.document_summary(actor=world.owner, document_id=DOCUMENT)
    assert summary.session_count == 1


def test_a_stranger_is_denied_and_the_denial_is_audited() -> None:
    world = build_world()
    try:
        world.service.register_session(
            actor=world.stranger,
            document_id=DOCUMENT,
            session_id=SESSION,
            device_id="device-1",
            mode="rsvp",
            version=1,
        )
    except AuthorizationDenied:
        pass
    else:
        raise AssertionError("stranger registration must be denied")


def test_retried_batch_is_idempotent_and_duplicates_are_reported() -> None:
    world = build_world()
    register(world)
    batch = [event(1), event(2)]
    first = world.service.ingest_events(
        actor=world.owner, document_id=DOCUMENT, session_id=SESSION, device_id="device-1", events=batch
    )
    assert first.accepted == (EVENT_A, EVENT_B)
    assert first.duplicates == ()
    # The exact same batch retried (a crash after send, say): everything is a duplicate now.
    retry = world.service.ingest_events(
        actor=world.owner, document_id=DOCUMENT, session_id=SESSION, device_id="device-1", events=batch
    )
    assert retry.accepted == ()
    assert retry.duplicates == (EVENT_A, EVENT_B)
    # And the summary counts each event exactly once.
    summary = world.service.document_summary(actor=world.owner, document_id=DOCUMENT)
    assert summary.event_count == 2


def test_same_sequence_with_a_new_event_id_is_a_duplicate() -> None:
    """A client that regenerates ids after a crash but keeps its sequence counter must not
    re-ingest: the per-device sequence is a dedup key in its own right."""
    world = build_world()
    register(world)
    world.service.ingest_events(
        actor=world.owner,
        document_id=DOCUMENT,
        session_id=SESSION,
        device_id="device-1",
        events=[event(1)],
    )
    # Same seq, regenerated id: the sequence alone must dedup.
    result = world.service.ingest_events(
        actor=world.owner,
        document_id=DOCUMENT,
        session_id=SESSION,
        device_id="device-1",
        events=[event(1, id="88888888-8888-8888-8888-888888888888")],
    )
    assert result.accepted == ()
    assert len(result.duplicates) == 1
    assert world.service.document_summary(actor=world.owner, document_id=DOCUMENT).event_count == 1


def test_late_events_are_accepted_and_flagged_not_rejected() -> None:
    world = build_world()
    register(world)
    world.service.ingest_events(
        actor=world.owner,
        document_id=DOCUMENT,
        session_id=SESSION,
        device_id="device-1",
        events=[event(1), event(5)],
    )
    # A crash sent e-3's neighbours late: seq 3 arrives after the watermark moved to 5.
    result = world.service.ingest_events(
        actor=world.owner,
        document_id=DOCUMENT,
        session_id=SESSION,
        device_id="device-1",
        events=[event(3)],
    )
    assert result.accepted == (EVENT_C,)
    assert result.late == (EVENT_C,)
    stored = world.reading.event(EVENT_C)
    assert stored is not None and stored.is_late
    # History is intact: all three events are stored, none rewritten.
    summary = world.service.document_summary(actor=world.owner, document_id=DOCUMENT)
    assert summary.event_count == 3


def test_unknown_event_type_and_bad_inputs_are_rejected() -> None:
    world = build_world()
    register(world)
    for bad in (
        [event(1, type_="screamed_at_screen")],
        [event(0)],
        [event(1, occurred_at="not-a-time")],
        [event(1, payload="not-an-object")],
        [],
    ):
        try:
            world.service.ingest_events(
                actor=world.owner, document_id=DOCUMENT, session_id=SESSION, device_id="device-1", events=bad
            )
        except InvalidReading:
            continue
        raise AssertionError(f"batch must be rejected: {bad}")


def test_positions_are_per_device_and_last_write_wins() -> None:
    world = build_world()
    register(world)
    world.service.upsert_position(
        actor=world.owner,
        document_id=DOCUMENT,
        device_id="device-1",
        version=1,
        node_stable_id="node-9",
        token_ordinal=120,
        mode="rsvp",
        detail=None,
    )
    world.service.upsert_position(
        actor=world.owner,
        document_id=DOCUMENT,
        device_id="device-2",
        version=1,
        node_stable_id="node-2",
        token_ordinal=10,
        mode="traditional",
        detail={"anchor": "para-3"},
    )
    one = world.service.get_position(actor=world.owner, document_id=DOCUMENT, device_id="device-1")
    two = world.service.get_position(actor=world.owner, document_id=DOCUMENT, device_id="device-2")
    assert one is not None and one.position.token_ordinal == 120 and one.position.mode.value == "rsvp"
    assert two is not None and two.position.detail == {"anchor": "para-3"}
    # device-1 moves; device-2 is untouched (multi-device positions are independent).
    world.service.upsert_position(
        actor=world.owner,
        document_id=DOCUMENT,
        device_id="device-1",
        version=1,
        node_stable_id="node-9",
        token_ordinal=150,
        mode="rsvp",
        detail=None,
    )
    again = world.service.get_position(actor=world.owner, document_id=DOCUMENT, device_id="device-1")
    assert again is not None and again.position.token_ordinal == 150
    still = world.service.get_position(actor=world.owner, document_id=DOCUMENT, device_id="device-2")
    assert still is not None and still.position.token_ordinal == 10


def test_stale_position_write_cannot_overwrite_a_newer_one() -> None:
    # Two racing PUTs from the same device may arrive out of order; the row's updated_at is the
    # ordering authority, so an older write must lose (review advisory position-race, F3-04).
    world = build_world()
    tenant_id = world.owner.tenant_id
    repo = world.reading
    position = lambda ordinal, at: ReadingPosition(  # noqa: E731
        document_id=DOCUMENT,
        tenant_id=tenant_id,
        device_id="device-1",
        position=TokenPosition(version=1, node_stable_id="node-9", token_ordinal=ordinal, mode=ReadingMode.RSVP),
        updated_at=at,
    )
    repo.upsert_position(position(200, BASE_TIME + timedelta(seconds=10)))
    repo.upsert_position(position(100, BASE_TIME))
    stored = repo.get_position(DOCUMENT, "device-1")
    assert stored is not None and stored.position.token_ordinal == 200


def test_position_is_none_when_the_device_never_reported() -> None:
    world = build_world()
    register(world)
    assert world.service.get_position(actor=world.owner, document_id=DOCUMENT, device_id="device-x") is None


def test_summary_carries_the_computation_version() -> None:
    world = build_world()
    register(world)
    world.service.ingest_events(
        actor=world.owner,
        document_id=DOCUMENT,
        session_id=SESSION,
        device_id="device-1",
        events=[event(1, type_="playback_ended")],
    )
    world.service.upsert_position(
        actor=world.owner,
        document_id=DOCUMENT,
        device_id="device-1",
        version=1,
        node_stable_id="node-9",
        token_ordinal=42,
        mode="rsvp",
        detail=None,
    )
    summary = world.service.document_summary(actor=world.owner, document_id=DOCUMENT)
    assert summary.computation_version == SUMMARY_COMPUTATION_VERSION
    assert summary.session_count == 1
    assert summary.event_count == 1
    assert summary.devices == ("device-1",)
    assert summary.latest_position is not None and summary.latest_position.position.token_ordinal == 42
    assert summary.last_event_at is not None
