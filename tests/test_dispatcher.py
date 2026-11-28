import asyncio
from datetime import datetime

from pacer.clock import IST, SimClock
from pacer.config import PacerConfig
from pacer.dispatcher import Dispatcher
from pacer.scheduler import QueueItem
from pacer.slots import SlotPool
from pacer.store import Store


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
