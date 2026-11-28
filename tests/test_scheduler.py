import asyncio
from datetime import datetime

from pacer.clock import IST, SimClock
from pacer.config import PacerConfig
from pacer.dispatcher import Dispatcher
from pacer.scheduler import QueueItem, Scheduler
from pacer.slots import SlotPool
from pacer.store import Store


def test_two_schedulers_claim_same_borrower_only_once():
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
        cfg = PacerConfig(batch_size=200)
        schedulers = [
            Scheduler("sched-a", store, queue, clock, cfg),
            Scheduler("sched-b", store, queue, clock, cfg),
        ]

        counts = await asyncio.gather(*(scheduler.tick() for scheduler in schedulers))

        assert sum(counts) == 1
        assert queue.qsize() == 1
        item = await queue.get()
        assert item.borrower_id == 1
        assert item.owner in {"sched-a", "sched-b"}

    asyncio.run(go())


def test_dispatcher_rejects_queue_item_with_wrong_owner():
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
        await store.claim_due(clock.now(), 3, 1, "sched-a", 600)

        class Telephony:
            async def dial(self, borrower_id: int, phone: str):
                raise AssertionError("wrong-owner item must not dial")

        queue = asyncio.Queue()
        slots = SlotPool(1)
        dispatcher = Dispatcher(
            store,
            queue,
            Telephony(),
            slots,
            clock,
            PacerConfig(),
        )

        await dispatcher.handle(QueueItem(1, clock.now(), "sched-b"))

        assert slots.free == 1
        assert (await store.get(1)).attempts == 0

    asyncio.run(go())


def test_expired_claim_can_be_reclaimed_by_another_owner():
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
        await store.claim_due(clock.now(), 3, 1, "sched-a", 1)
        store.db.execute(
            "UPDATE borrowers SET claim_until = ? WHERE id = 1",
            ((clock.now()).isoformat(),),
        )
        store.db.commit()

        reclaimed = await store.claim_due(clock.now(), 3, 1, "sched-b", 600)

        assert len(reclaimed) == 1
        assert reclaimed[0].claim_owner == "sched-b"

    asyncio.run(go())
