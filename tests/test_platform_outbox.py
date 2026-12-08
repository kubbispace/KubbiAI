"""Transactional outbox: atomic with the change, one consumer per event (lease), exactly-once
effects for handlers that mark the event in their own transaction, backoff on failure."""

import time

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select, update

from kubbiai.platform.shared.adapters.db import Database
from kubbiai.platform.shared.adapters.outbox import MAX_ATTEMPTS, OutboxConsumer, SqlOutbox, outbox
from kubbiai.platform.shared.domain.errors import Conflict
from kubbiai.platform.shared.domain.events import DomainEvent


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'outbox.db'}", connect_args={"check_same_thread": False})
    outbox.metadata.create_all(engine, tables=[outbox])
    yield Database(engine, Fernet(Fernet.generate_key()))
    engine.dispose()


def rows(db):
    with db.read() as c:
        return [dict(r) for r in c.execute(select(outbox).order_by(outbox.c.id)).mappings()]


def consumer(db):
    item = OutboxConsumer(db, SqlOutbox(db))
    item.start()
    return item


async def test_an_event_exists_only_if_its_transaction_commits(db):
    writer = SqlOutbox(db)
    with pytest.raises(RuntimeError), db.begin() as tx:
        writer.publish(tx, DomainEvent("card.created", {"key": "X-1"}))
        raise RuntimeError("the change failed")
    assert rows(db) == []
    with db.begin() as tx:
        writer.publish(tx, DomainEvent("card.created", {"key": "X-2"}))
    assert [r["payload"] for r in rows(db)] == [{"key": "X-2"}]


async def test_each_event_is_handled_once_across_consumers(db):
    writer = SqlOutbox(db)
    with db.begin() as tx:
        for n in range(3):
            writer.publish(tx, DomainEvent("thing.happened", {"n": n}))
    first, second = consumer(db), consumer(db)
    seen = []

    async def handler(event):
        seen.append(event.data["n"])

    first.register("thing.happened", handler)
    second.register("thing.happened", handler)
    # The second consumer claims while the first holds the leases: nothing is left for it.
    claimed = first._claim()
    assert second._claim() == []
    for event in claimed:
        await first.handlers[event.type](event)
        first._finish(event, None)
    assert await second.drain() == 0
    assert sorted(seen) == [0, 1, 2] and {r["status"] for r in rows(db)} == {"processed"}


async def test_a_handler_marks_the_event_with_its_own_effect_and_a_lost_lease_rolls_back(db):
    writer = SqlOutbox(db)
    with db.begin() as tx:
        writer.publish(tx, DomainEvent("notify", {}))
    stale, fresh = consumer(db), consumer(db)
    (event,) = stale._claim()
    # The first worker stalls past its lease; another takes the event over.
    with db.begin() as tx:
        tx.execute(update(outbox).values(leased_until=time.time() - 1))
    (taken,) = fresh._claim()
    with pytest.raises(Conflict), db.begin() as tx:
        stale.writer.done(tx, event)  # the stalled worker's effect is rolled back with its mark
    with db.begin() as tx:
        fresh.writer.done(tx, taken)
    fresh._finish(taken, None)
    assert rows(db)[0]["status"] == "processed"
    with pytest.raises(Conflict), db.begin() as tx:
        fresh.writer.done(tx, taken)  # a replay finds it already processed


async def test_failures_back_off_and_give_up(db):
    writer = SqlOutbox(db)
    with db.begin() as tx:
        writer.publish(tx, DomainEvent("fragile", {}))
    worker = consumer(db)

    async def broken(_event):
        raise ValueError("upstream down")

    worker.register("fragile", broken)
    assert await worker.drain() == 1
    failed = rows(db)[0]
    assert failed["status"] == "pending" and failed["attempts"] == 1 and failed["available_at"] > time.time()
    assert await worker.drain() == 0  # not due yet: no busy loop
    for _ in range(MAX_ATTEMPTS):
        with db.begin() as tx:
            tx.execute(update(outbox).values(available_at=0))
        await worker.drain()
    assert rows(db)[0]["status"] == "failed" and rows(db)[0]["attempts"] == MAX_ATTEMPTS


async def test_one_handler_per_event_type(db):
    worker = consumer(db)

    async def handler(_event):
        return None

    worker.register("x", handler)
    with pytest.raises(ValueError):
        worker.register("x", handler)


def test_schema_upgrade_adds_later_columns_once():
    from sqlalchemy import inspect, text

    from kubbiai.platform.store import upgrade

    engine = create_engine("sqlite://")
    with engine.begin() as c:
        c.execute(
            text(
                "CREATE TABLE platform_notifications (id INTEGER PRIMARY KEY, subject VARCHAR(256) NOT NULL, "
                "card_id INTEGER, title VARCHAR(200) NOT NULL, body TEXT NOT NULL, actor VARCHAR(300), "
                "read BOOLEAN NOT NULL, created_at FLOAT NOT NULL)"
            )
        )
    upgrade(engine)
    upgrade(engine)
    columns = {c["name"] for c in inspect(engine).get_columns("platform_notifications")}
    assert {"card_key", "event_id"} <= columns
    assert "platform_outbox" in inspect(engine).get_table_names()
    engine.dispose()
