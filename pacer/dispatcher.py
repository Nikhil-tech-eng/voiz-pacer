"""Dispatcher: workers pull borrowers off the queue and place calls."""
import asyncio
import logging
import time
from datetime import timedelta

from .clock import SimClock
from .compliance import next_calling_window, within_calling_window
from .config import PacerConfig
from .retry import RETRYABLE, next_attempt_at
from .scheduler import QueueItem
from .slots import SlotPool
from .store import Store
from .telephony import MockTelephony, RateLimited, TelephonyError

log = logging.getLogger("pacer.dispatcher")
DIAL_START_GUARD_S = 5.0


class Dispatcher:
    def __init__(self, store: Store, queue: asyncio.Queue, telephony: MockTelephony,
                 slots: SlotPool, clock: SimClock, cfg: PacerConfig):
        self.store = store
        self.queue = queue
        self.tel = telephony
        self.slots = slots
        self.clock = clock
        self.cfg = cfg
        self.stop_event = None
        self.last_successful_dial = None

    async def handle(self, item: QueueItem) -> None:
        b = await self.store.get(item.borrower_id)
        if item.owner and not await self.store.claim_is_current(
            item.borrower_id, item.owner, self.clock.now()
        ):
            return
        if not item.owner and b.status == "in_progress":
            return  # another worker already has this borrower

        await self.slots.acquire()
        slot_held = [True]
        dial_time = self.clock.now()
        if not within_calling_window(dial_time, self.cfg):
            await self.store.reschedule_for_window(
                b.id,
                next_calling_window(dial_time, self.cfg),
            )
            self.slots.release()
            return
        try:
            vendor_call_time = self.clock.now()
            if not within_calling_window(vendor_call_time, self.cfg):
                await self.store.reschedule_for_window(
                    b.id,
                    next_calling_window(vendor_call_time, self.cfg),
                )
                return
            await self.store.mark_in_progress(b.id)
            call_start = self.clock.now() + timedelta(seconds=DIAL_START_GUARD_S)
            if not within_calling_window(call_start, self.cfg):
                await self.store.reschedule_for_window(
                    b.id,
                    next_calling_window(call_start, self.cfg),
                )
                return

            if not await self._wait_for_vendor_start_slot(b.id, item.owner, slot_held):
                return

            if self.stop_event and self.stop_event.is_set():
                return

            if not await self.store.pre_dial_allowed(
                b.id,
                item.owner,
                self.clock.now(),
                self.cfg.max_attempts_per_day,
                600,
            ):
                return

            call_start = self.clock.now() + timedelta(seconds=DIAL_START_GUARD_S)
            if not within_calling_window(call_start, self.cfg):
                await self.store.reschedule_for_window(
                    b.id,
                    next_calling_window(call_start, self.cfg),
                    item.owner or None,
                )
                return

            if self.stop_event and self.stop_event.is_set():
                return

            started = self.clock.now()
            log.info("dialing borrower=%s", b.id)
            try:
                result = await asyncio.wait_for(
                    self.tel.dial(b.id, b.phone),
                    timeout=self.cfg.dial_timeout_s / self.clock.speed,
                )
            except asyncio.TimeoutError:
                now = self.clock.now()
                attempt_no, attempt_id = await self._record_placed_attempt(
                    b.id, started
                )
                await self.store.finish_attempt(attempt_id, now, "timed_out")
                at = next_attempt_at(now, attempt_no, self.cfg)
                await self.store.schedule_retry(b.id, at, "timed_out")
                log.warning("dial timed out borrower=%s", b.id)
                return
            except RateLimited:
                at = next_attempt_at(self.clock.now(), b.attempts, self.cfg)
                await self.store.schedule_retry(b.id, at, "rate_limited")
                return
            except TelephonyError:
                now = self.clock.now()
                attempt_no, attempt_id = await self._record_placed_attempt(
                    b.id, started
                )
                await self.store.finish_attempt(attempt_id, now, "failed")
                await self._after_call(b.id, attempt_no, "failed")
                log.warning("dial failed borrower=%s", b.id)
                return
            except Exception:
                await self.store.schedule_retry(
                    b.id,
                    next_attempt_at(self.clock.now(), b.attempts, self.cfg),
                    "dispatcher_error",
                )
                log.warning("dial failed borrower=%s", b.id)
                return

            self.last_successful_dial = time.monotonic()
            attempt_no, attempt_id = await self._record_placed_attempt(
                b.id, started
            )
            await self.store.finish_attempt(attempt_id, self.clock.now(), result.outcome)
            await self._after_call(b.id, attempt_no, result.outcome)
            log.info("call ended borrower=%s outcome=%s", b.id, result.outcome)
        finally:
            await self.store.release_if_in_progress(
                b.id,
                self.clock.now(),
                item.owner or None,
            )
            if slot_held[0]:
                self.slots.release()

    async def _wait_for_vendor_start_slot(
        self,
        borrower_id: int,
        owner: str,
        slot_held: list[bool],
    ) -> bool:
        while True:
            call_start = self.clock.now() + timedelta(seconds=DIAL_START_GUARD_S)
            if not within_calling_window(call_start, self.cfg):
                await self.store.reschedule_for_window(
                    borrower_id,
                    next_calling_window(call_start, self.cfg),
                    owner or None,
                )
                return False

            status, available_at = await self.store.reserve_vendor_start(
                borrower_id,
                owner,
                self.cfg.max_attempts_per_day,
                600,
                self.cfg.dial_timeout_s + 60,
                self.cfg.vendor_start_spacing_s,
            )
            if status == "reserved":
                call_start = self.clock.now() + timedelta(seconds=DIAL_START_GUARD_S)
                if not within_calling_window(call_start, self.cfg):
                    await self.store.reschedule_for_window(
                        borrower_id,
                        next_calling_window(call_start, self.cfg),
                        owner or None,
                    )
                    return False
                return True
            if status != "wait":
                return False

            wait_seconds = max(
                0.0,
                (available_at - self.clock.now()).total_seconds(),
            )
            self.slots.release()
            slot_held[0] = False
            await self.clock.sleep(wait_seconds)
            await self.slots.acquire()
            slot_held[0] = True

    async def _record_placed_attempt(self, borrower_id: int, started):
        attempt_no = await self.store.increment_attempts(borrower_id)
        attempt_id = await self.store.insert_attempt(
            borrower_id, attempt_no, started
        )
        await self.store.record_dial_start(borrower_id, started)
        return attempt_no, attempt_id

    async def _after_call(self, borrower_id: int, attempt_no: int, outcome: str) -> None:
        if outcome in RETRYABLE and attempt_no < self.cfg.max_attempts_per_day:
            at = next_attempt_at(self.clock.now(), attempt_no, self.cfg)
            await self.store.schedule_retry(borrower_id, at, outcome)
        else:
            await self.store.close(borrower_id, outcome)

    async def worker(self, wid: int, stop: asyncio.Event) -> None:
        self.stop_event = stop
        while not stop.is_set():
            try:
                item = await asyncio.wait_for(self.queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            if stop.is_set():
                self.queue.put_nowait(item)
                self.queue.task_done()
                return
            try:
                await self.handle(item)
            except Exception as error:
                log.error(
                    "worker %d failed for borrower=%s error_type=%s",
                    wid,
                    item.borrower_id,
                    type(error).__name__,
                )
            finally:
                self.queue.task_done()
