import asyncio
from datetime import datetime, timedelta

from pacer.clock import IST, SimClock
from pacer.config import PacerConfig
from pacer.dispatcher import Dispatcher
from pacer.scheduler import QueueItem
from pacer.slots import SlotPool
from pacer.store import Store
from pacer.telephony import CallResult


class HungTelephony:
    async def dial(self, borrower_id: int, phone: str):
        await asyncio.sleep(1)


def test_hung_call_releases_slot_and_borrower():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = Store(clock)
        store.seed([{
            "id": 1,
            "lender_id": "LENDER_A",
            "name": "Test Borrower",
            "phone": "9999999999",
            "amount_due": 100,
            "next_attempt_at": clock.now().isoformat(),
        }])
        queue = asyncio.Queue()
        slots = SlotPool(1)
        cfg = PacerConfig(dial_timeout_s=1)
        dispatcher = Dispatcher(store, queue, HungTelephony(), slots, clock, cfg)

        await dispatcher.handle(QueueItem(1, clock.now()))

        borrower = await store.get(1)
        assert slots.free == 1
        assert borrower.status == "pending"

    asyncio.run(go())


def test_hung_call_retries_with_normal_backoff():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = Store(clock)
        store.seed([{
            "id": 1,
            "lender_id": "LENDER_A",
            "name": "Test Borrower",
            "phone": "9999999999",
            "amount_due": 100,
            "next_attempt_at": clock.now().isoformat(),
        }])
        queue = asyncio.Queue()
        slots = SlotPool(1)
        cfg = PacerConfig(dial_timeout_s=1)
        dispatcher = Dispatcher(store, queue, HungTelephony(), slots, clock, cfg)

        call_started = clock.now()
        await dispatcher.handle(QueueItem(1, call_started))

        borrower = await store.get(1)
        next_attempt = datetime.fromisoformat(borrower.next_attempt_at)
        assert next_attempt >= call_started + timedelta(minutes=30)

    asyncio.run(go())


class RecordingTelephony:
    def __init__(self):
        self.dials = []

    async def dial(self, borrower_id: int, phone: str):
        self.dials.append(borrower_id)
        return CallResult("no_answer", 5)


def test_dispatcher_reschedules_outside_window_without_attempt():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 19, 0, tzinfo=IST), speed=1200)
        store = Store(clock)
        store.seed([{
            "id": 1,
            "lender_id": "LENDER_A",
            "name": "Test Borrower",
            "phone": "9999999999",
            "amount_due": 100,
            "next_attempt_at": clock.now().isoformat(),
        }])
        claimed = await store.claim_due(clock.now(), 3, 1, "sched-a", 660)
        assert len(claimed) == 1

        tel = RecordingTelephony()
        dispatcher = Dispatcher(
            store,
            asyncio.Queue(),
            tel,
            SlotPool(1),
            clock,
            PacerConfig(dial_timeout_s=600),
        )

        await dispatcher.handle(QueueItem(1, clock.now(), "sched-a"))

        borrower = await store.get(1)
        assert tel.dials == []
        assert borrower.status == "pending"
        assert borrower.attempts == 0
        assert datetime.fromisoformat(borrower.next_attempt_at) == datetime(
            2026, 11, 25, 8, 0, tzinfo=IST
        )

    asyncio.run(go())


def test_dispatcher_skips_ptp_even_outside_cooldown():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = Store(clock)
        store.seed([{
            "id": 1,
            "lender_id": "LENDER_A",
            "name": "Test Borrower",
            "phone": "9999999999",
            "amount_due": 100,
            "next_attempt_at": clock.now().isoformat(),
        }])
        claimed = await store.claim_due(clock.now(), 3, 1, "sched-a", 660)
        assert len(claimed) == 1

        store.db.execute(
            "UPDATE borrowers SET last_outcome = 'ptp' WHERE id = 1"
        )
        store.db.commit()

        tel = RecordingTelephony()
        dispatcher = Dispatcher(
            store,
            asyncio.Queue(),
            tel,
            SlotPool(1),
            clock,
            PacerConfig(dial_timeout_s=600),
        )

        await dispatcher.handle(QueueItem(1, clock.now(), "sched-a"))

        assert tel.dials == []
        borrower = await store.get(1)
        assert borrower.attempts == 0

    asyncio.run(go())


def test_dispatcher_skips_dial_during_ten_minute_cooldown():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = Store(clock)
        store.seed([{
            "id": 1,
            "lender_id": "LENDER_A",
            "name": "Test Borrower",
            "phone": "9999999999",
            "amount_due": 100,
            "next_attempt_at": clock.now().isoformat(),
        }])
        claimed = await store.claim_due(clock.now(), 3, 1, "sched-a", 660)
        assert len(claimed) == 1
        await store.record_dial_start(1, clock.now() - timedelta(seconds=30))

        tel = RecordingTelephony()
        dispatcher = Dispatcher(
            store,
            asyncio.Queue(),
            tel,
            SlotPool(1),
            clock,
            PacerConfig(dial_timeout_s=600),
        )

        await dispatcher.handle(QueueItem(1, clock.now(), "sched-a"))

        assert tel.dials == []
        borrower = await store.get(1)
        assert borrower.attempts == 0

    asyncio.run(go())


def test_dispatcher_skips_done_and_attempt_capped_borrowers():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = Store(clock)
        store.seed([{
            "id": 1,
            "lender_id": "LENDER_A",
            "name": "Test Borrower",
            "phone": "9999999999",
            "amount_due": 100,
            "next_attempt_at": clock.now().isoformat(),
        }])
        store.db.execute(
            "UPDATE borrowers SET status = 'done', attempts = 3,"
            " claim_owner = 'sched-a', claim_until = ? WHERE id = 1",
            ((clock.now() + timedelta(minutes=10)).isoformat(),),
        )
        store.db.commit()

        tel = RecordingTelephony()
        dispatcher = Dispatcher(
            store,
            asyncio.Queue(),
            tel,
            SlotPool(1),
            clock,
            PacerConfig(dial_timeout_s=600, max_attempts_per_day=3),
        )

        await dispatcher.handle(QueueItem(1, clock.now(), "sched-a"))

        assert tel.dials == []
        borrower = await store.get(1)
        assert borrower.attempts == 3

    asyncio.run(go())
