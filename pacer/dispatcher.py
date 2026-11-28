"""Dispatcher: workers pull borrowers off the queue and place calls."""
import asyncio
import logging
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


class Dispatcher:
    def __init__(self, store: Store, queue: asyncio.Queue, telephony: MockTelephony,
                 slots: SlotPool, clock: SimClock, cfg: PacerConfig):
        self.store = store
        self.queue = queue
        self.tel = telephony
        self.slots = slots
        self.clock = clock
        self.cfg = cfg

    async def handle(self, item: QueueItem) -> None:
        b = await self.store.get(item.borrower_id)
        if item.owner and not await self.store.claim_is_current(
            item.borrower_id, item.owner, self.clock.now()
        ):
            return
        if not item.owner and b.status == "in_progress":
            return  # another worker already has this borrower

        await self.slots.acquire()
        if item.owner:
            renewed = await self.store.renew_claim(
                b.id,
                item.owner,
                self.clock.now(),
                self.cfg.dial_timeout_s + 60,
            )
            if not renewed:
                self.slots.release()
                return
        allowed = await self.store.pre_dial_allowed(
            b.id,
            item.owner,
            self.clock.now(),
            self.cfg.max_attempts_per_day,
            600,
        )
        if not allowed:
            current = await self.store.get(b.id)
            if current.last_outcome == "ptp":
                await self.store.close(b.id, "ptp")
            elif current.status == "done" or current.attempts >= self.cfg.max_attempts_per_day:
                await self.store.close(b.id, "closed")
            self.slots.release()
            return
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
            started = self.clock.now()
            if not within_calling_window(started, self.cfg):
                await self.store.reschedule_for_window(
                    b.id,
                    next_calling_window(started, self.cfg),
                )
                return
            attempt_no = await self.store.increment_attempts(b.id)
            attempt_id = await self.store.insert_attempt(b.id, attempt_no, started)
            await self.store.record_dial_start(b.id, started)
            call_start = self.clock.now() + timedelta(seconds=1.0)
            if not within_calling_window(call_start, self.cfg):
                await self.store.cancel_unplaced_attempt(b.id, attempt_id)
                await self.store.reschedule_for_window(
                    b.id,
                    next_calling_window(call_start, self.cfg),
                )
                return

            log.info("dialing borrower=%s name=%s phone=%s due=INR %s attempt=%d",
                     b.id, b.name, b.phone, b.amount_due, attempt_no)
            try:
                result = await asyncio.wait_for(
                    self.tel.dial(b.id, b.phone),
                    timeout=self.cfg.dial_timeout_s / self.clock.speed,
                )
            except asyncio.TimeoutError:
                now = self.clock.now()
                await self.store.finish_attempt(attempt_id, now, "timed_out")
                at = next_attempt_at(now, attempt_no, self.cfg)
                await self.store.schedule_retry(b.id, at, "timed_out")
                log.warning("dial timed out borrower=%s", b.id)
                return
            except RateLimited:
                await self.store.clear_dial_start(b.id)
                await self.store.finish_attempt(attempt_id, self.clock.now(), "rate_limited")
                at = next_attempt_at(self.clock.now(), attempt_no, self.cfg)
                await self.store.schedule_retry(b.id, at, "rate_limited")
                return
            except TelephonyError as e:
                now = self.clock.now()
                await self.store.finish_attempt(attempt_id, now, "failed")
                await self._after_call(b.id, attempt_no, "failed")
                log.warning("dial failed borrower=%s err=%s", b.id, e)
                return

            await self.store.finish_attempt(attempt_id, self.clock.now(), result.outcome)
            await self._after_call(b.id, attempt_no, result.outcome)
            log.info("call ended borrower=%s outcome=%s", b.id, result.outcome)
        finally:
            await self.store.release_if_in_progress(b.id, self.clock.now())
            self.slots.release()

    async def _after_call(self, borrower_id: int, attempt_no: int, outcome: str) -> None:
        if outcome in RETRYABLE and attempt_no < self.cfg.max_attempts_per_day:
            at = next_attempt_at(self.clock.now(), attempt_no, self.cfg)
            await self.store.schedule_retry(borrower_id, at, outcome)
        else:
            await self.store.close(borrower_id, outcome)

    async def worker(self, wid: int, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                item = await asyncio.wait_for(self.queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            try:
                await self.handle(item)
            except Exception:
                log.exception("worker %d: unhandled error for borrower %s", wid, item.borrower_id)
