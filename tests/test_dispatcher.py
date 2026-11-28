import asyncio
import io
import logging
from datetime import datetime, timedelta

import pytest

from pacer.clock import IST, SimClock
from pacer.config import PacerConfig
from pacer.dispatcher import Dispatcher
from pacer.scheduler import QueueItem
from pacer.slots import SlotPool
from pacer.store import Store
from pacer.telephony import CallResult, MockTelephony, RateLimited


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


class DelayedRecordingTelephony(RecordingTelephony):
    def __init__(self, clock):
        super().__init__()
        self.clock = clock

    async def dial(self, borrower_id: int, phone: str):
        await self.clock.sleep(2)
        self.dials.append(borrower_id)
        return CallResult("no_answer", 5)


class RateLimitedTelephony:
    async def dial(self, borrower_id: int, phone: str):
        raise RateLimited("429 Too Many Requests")


class OwnErrorTelephony:
    async def dial(self, borrower_id: int, phone: str):
        raise RuntimeError("dispatcher test vendor transport error")


class CdrRecordingTelephony:
    def __init__(self, hang=False):
        self.cdrs = []
        self.hang = hang

    async def dial(self, borrower_id: int, phone: str):
        self.cdrs.append(borrower_id)
        if self.hang:
            await asyncio.sleep(1)
        return CallResult("no_answer", 5)


class BlockingFirstCallTelephony:
    def __init__(self):
        self.started = asyncio.Event()
        self.release_first = asyncio.Event()
        self.dials = []

    async def dial(self, borrower_id: int, phone: str):
        self.dials.append(borrower_id)
        if len(self.dials) == 1:
            self.started.set()
            await self.release_first.wait()
            return CallResult("ptp", 5)
        return CallResult("no_answer", 5)


async def _seed_claimed_borrower(clock):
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
    return store


def test_two_workers_only_dial_a_borrower_once_concurrently():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = await _seed_claimed_borrower(clock)
        tel = BlockingFirstCallTelephony()
        dispatcher = Dispatcher(
            store,
            asyncio.Queue(),
            tel,
            SlotPool(2),
            clock,
            PacerConfig(dial_timeout_s=600),
        )
        item = QueueItem(1, clock.now(), "sched-a")
        first = asyncio.create_task(dispatcher.handle(item))

        try:
            await asyncio.wait_for(tel.started.wait(), timeout=1)
            await asyncio.wait_for(dispatcher.handle(item), timeout=1)
            assert tel.dials == [1]
        finally:
            tel.release_first.set()
            await first

    asyncio.run(go())


def test_dispatcher_does_not_burn_attempt_on_429():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = await _seed_claimed_borrower(clock)
        dispatcher = Dispatcher(
            store,
            asyncio.Queue(),
            RateLimitedTelephony(),
            SlotPool(1),
            clock,
            PacerConfig(dial_timeout_s=600),
        )

        await dispatcher.handle(QueueItem(1, clock.now(), "sched-a"))

        borrower = await store.get(1)
        assert borrower.attempts == 0
        assert len(store.attempts_snapshot()) == 0

    asyncio.run(go())


def test_concurrent_dispatchers_stay_under_vendor_start_limit():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = Store(clock)
        store.seed([{
            "id": borrower_id,
            "lender_id": "LENDER_A",
            "name": "Test Borrower",
            "phone": "9999999999",
            "amount_due": 100,
            "next_attempt_at": clock.now().isoformat(),
        } for borrower_id in range(1, 36)])
        tel = MockTelephony(clock, seed=3, hang_rate=0)
        dispatcher = Dispatcher(
            store,
            asyncio.Queue(),
            tel,
            SlotPool(35),
            clock,
            PacerConfig(max_concurrency=35, workers=35, dial_timeout_s=600),
        )

        await asyncio.gather(*(
            dispatcher.handle(QueueItem(borrower_id, clock.now()))
            for borrower_id in range(1, 36)
        ))

        assert tel.rate_limited == 0
        assert len(tel.cdrs) == 35

    asyncio.run(go())


def test_vendor_start_reservations_share_the_configured_spacing():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1)
        store = Store(clock)
        store.seed([{
            "id": borrower_id,
            "lender_id": "LENDER_A",
            "name": "Test Borrower",
            "phone": "9999999999",
            "amount_due": 100,
            "next_attempt_at": clock.now().isoformat(),
        } for borrower_id in (1, 2)])
        claimed = await store.claim_due(clock.now(), 3, 2, "sched-a", 660)
        assert len(claimed) == 2

        first_status, first_at = await store.reserve_vendor_start(
            1, "sched-a", 3, 600, 660, 2.2
        )
        second_status, available_at = await store.reserve_vendor_start(
            2, "sched-a", 3, 600, 660, 2.2
        )

        assert first_status == "reserved"
        assert second_status == "wait"
        assert available_at >= first_at + timedelta(seconds=2.2)

    asyncio.run(go())


def test_dispatcher_rechecks_lease_after_waiting_for_vendor_slot():
    class ReassigningStore(Store):
        def __init__(self, clock):
            super().__init__(clock)
            self.changed_owner = False

        async def reserve_vendor_start(
            self,
            borrower_id,
            owner,
            max_attempts,
            cooldown_seconds,
            lease_seconds,
            spacing_seconds,
        ):
            if not self.changed_owner:
                self.db.execute(
                    "UPDATE borrowers SET claim_owner = 'sched-b', claim_until = ? WHERE id = 1",
                    ((self.clock.now() + timedelta(minutes=10)).isoformat(),),
                )
                self.db.commit()
                self.changed_owner = True
                return "wait", self.clock.now() + timedelta(seconds=2.2)
            return "stale", self.clock.now()

    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = ReassigningStore(clock)
        store.seed([{
            "id": 1,
            "lender_id": "LENDER_A",
            "name": "Test Borrower",
            "phone": "9999999999",
            "amount_due": 100,
            "next_attempt_at": clock.now().isoformat(),
        }])
        await store.claim_due(clock.now(), 3, 1, "sched-a", 660)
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
        assert borrower.claim_owner == "sched-b"
        assert borrower.status == "in_progress"

    asyncio.run(go())


@pytest.mark.parametrize("changed_state", ["expired_lease", "ptp", "cooldown"])
def test_dispatcher_revalidates_borrower_after_vendor_slot_wait(changed_state):
    class StateChangingStore(Store):
        def __init__(self, clock):
            super().__init__(clock)
            self.saw_wait = False
            self.changed_state = False

        async def reserve_vendor_start(
            self,
            borrower_id,
            owner,
            max_attempts,
            cooldown_seconds,
            lease_seconds,
            spacing_seconds,
        ):
            status, available_at = await super().reserve_vendor_start(
                borrower_id,
                owner,
                max_attempts,
                cooldown_seconds,
                lease_seconds,
                spacing_seconds,
            )
            if status == "wait":
                self.saw_wait = True
            elif status == "reserved" and self.saw_wait and not self.changed_state:
                now = self.clock.now()
                if changed_state == "expired_lease":
                    self.db.execute(
                        "UPDATE borrowers SET claim_until = ? WHERE id = ?",
                        ((now - timedelta(seconds=1)).isoformat(), borrower_id),
                    )
                elif changed_state == "ptp":
                    self.db.execute(
                        "UPDATE borrowers SET status = 'done', last_outcome = 'ptp',"
                        " claim_owner = NULL, claim_until = NULL WHERE id = ?",
                        (borrower_id,),
                    )
                else:
                    self.db.execute(
                        "UPDATE borrowers SET last_dial_started_at = ? WHERE id = ?",
                        (now.isoformat(), borrower_id),
                    )
                self.db.commit()
                self.changed_state = True
            return status, available_at

    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = StateChangingStore(clock)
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
            "UPDATE vendor_start_limiter SET last_reserved_at = ? WHERE id = 1",
            (clock.now().isoformat(),),
        )
        store.db.commit()

        tel = RecordingTelephony()
        dispatcher = Dispatcher(
            store,
            asyncio.Queue(),
            tel,
            SlotPool(1),
            clock,
            PacerConfig(dial_timeout_s=600, vendor_start_spacing_s=60),
        )
        await dispatcher.handle(QueueItem(1, clock.now(), "sched-a"))

        borrower = await store.get(1)
        assert store.saw_wait
        assert store.changed_state
        assert tel.dials == []
        assert borrower.attempts == 0

    asyncio.run(go())


def test_dispatcher_rechecks_calling_window_after_final_store_validation():
    class SlowPreDialStore(Store):
        def __init__(self, clock):
            super().__init__(clock)
            self.pre_dial_checked = False
            self.validation_finished_at = None

        async def pre_dial_allowed(
            self,
            borrower_id,
            owner,
            now,
            max_attempts,
            cooldown_seconds,
            reservation_at=None,
        ):
            allowed = await super().pre_dial_allowed(
                borrower_id,
                owner,
                now,
                max_attempts,
                cooldown_seconds,
                reservation_at,
            )
            self.pre_dial_checked = True
            await self.clock.sleep(20)
            self.validation_finished_at = self.clock.now()
            return allowed

    async def go():
        clock = SimClock(datetime(2026, 11, 24, 18, 59, 45, tzinfo=IST), speed=100)
        store = SlowPreDialStore(clock)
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
        assert store.pre_dial_checked
        assert store.validation_finished_at >= datetime(
            2026, 11, 24, 19, 0, tzinfo=IST
        )
        assert tel.dials == []
        assert borrower.attempts == 0
        assert borrower.status == "pending"
        assert datetime.fromisoformat(borrower.next_attempt_at) == datetime(
            2026, 11, 25, 8, 0, tzinfo=IST
        )

    asyncio.run(go())


def test_dispatcher_rechecks_calling_window_after_waiting_for_vendor_slot():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 18, 59, 57, 500000, tzinfo=IST), speed=1200)
        store = await _seed_claimed_borrower(clock)
        store.db.execute(
            "UPDATE vendor_start_limiter SET last_reserved_at = ? WHERE id = 1",
            (clock.now().isoformat(),),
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

        borrower = await store.get(1)
        assert tel.dials == []
        assert borrower.status == "pending"
        assert borrower.attempts == 0
        assert datetime.fromisoformat(borrower.next_attempt_at) == datetime(
            2026, 11, 25, 8, 0, tzinfo=IST
        )

    asyncio.run(go())


def test_dispatcher_preserves_calling_window_for_vendor_latency():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 18, 59, 58, 800000, tzinfo=IST), speed=1)
        store = await _seed_claimed_borrower(clock)
        tel = DelayedRecordingTelephony(clock)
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

    asyncio.run(go())


def test_dispatcher_does_not_burn_attempt_on_own_error():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = await _seed_claimed_borrower(clock)
        dispatcher = Dispatcher(
            store,
            asyncio.Queue(),
            OwnErrorTelephony(),
            SlotPool(1),
            clock,
            PacerConfig(dial_timeout_s=600),
        )

        await dispatcher.handle(QueueItem(1, clock.now(), "sched-a"))

        borrower = await store.get(1)
        assert borrower.attempts == 0
        assert len(store.attempts_snapshot()) == 0

    asyncio.run(go())


def test_dispatcher_dial_log_contains_no_borrower_name_or_phone():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)
        store = await _seed_claimed_borrower(clock)
        dispatcher = Dispatcher(
            store,
            asyncio.Queue(),
            RecordingTelephony(),
            SlotPool(1),
            clock,
            PacerConfig(dial_timeout_s=600),
        )

        output = io.StringIO()
        handler = logging.StreamHandler(output)
        logger = logging.getLogger("pacer.dispatcher")
        previous_level = logger.level
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
        try:
            await dispatcher.handle(QueueItem(1, clock.now(), "sched-a"))
        finally:
            logger.removeHandler(handler)
            logger.setLevel(previous_level)

        logged = output.getvalue()
        assert "borrower=1" in logged
        assert "Test Borrower" not in logged
        assert "9999999999" not in logged

    asyncio.run(go())


def test_dispatcher_attempt_count_matches_placed_cdrs():
    async def go():
        clock = SimClock(datetime(2026, 11, 24, 12, 0, tzinfo=IST), speed=1200)

        success_store = await _seed_claimed_borrower(clock)
        success_tel = CdrRecordingTelephony()
        success_dispatcher = Dispatcher(
            success_store,
            asyncio.Queue(),
            success_tel,
            SlotPool(1),
            clock,
            PacerConfig(dial_timeout_s=600),
        )
        await success_dispatcher.handle(QueueItem(1, clock.now(), "sched-a"))

        hang_store = await _seed_claimed_borrower(clock)
        hang_tel = CdrRecordingTelephony(hang=True)
        hang_dispatcher = Dispatcher(
            hang_store,
            asyncio.Queue(),
            hang_tel,
            SlotPool(1),
            clock,
            PacerConfig(dial_timeout_s=1),
        )
        await hang_dispatcher.handle(QueueItem(1, clock.now(), "sched-a"))

        for store, cdrs in (
            (success_store, success_tel.cdrs),
            (hang_store, hang_tel.cdrs),
        ):
            borrower = await store.get(1)
            cdr_count = sum(cdr == 1 for cdr in cdrs)
            assert borrower.attempts == cdr_count
            assert len(store.attempts_snapshot()) == cdr_count

    asyncio.run(go())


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
