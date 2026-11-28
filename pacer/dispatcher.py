"""Dispatcher: workers pull borrowers off the queue and place calls."""
import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import Optional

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
        reservation_at = None
        reservation_completed = False
        vendor_started = False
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

            reservation_at = await self._wait_for_vendor_start_slot(
                b.id, item.owner, slot_held
            )
            if reservation_at is None:
                return

            if self.stop_event and self.stop_event.is_set():
                return

            if not await self.store.pre_dial_allowed(
                b.id,
                item.owner,
                self.clock.now(),
                self.cfg.max_attempts_per_day,
                600,
                reservation_at,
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

            started = reservation_at
            log.info("dialing borrower=%s", b.id)
            vendor_started = True
            try:
                result = await asyncio.wait_for(
                    self.tel.dial(b.id, b.phone),
                    timeout=self.cfg.dial_timeout_s / self.clock.speed,
                )
            except asyncio.TimeoutError:
                now = self.clock.now()
                await self.store.complete_dial_reservation(
                    b.id,
                    item.owner,
                    started,
                    now,
                    "timed_out",
                    self.cfg.max_attempts_per_day,
                    RETRYABLE | {"timed_out"},
                    self.cfg.retry_base_minutes,
                )
                reservation_completed = True
                log.warning("dial timed out borrower=%s", b.id)
                return
            except RateLimited:
                await self.store.cancel_dial_reservation(b.id, started)
                reservation_completed = True
                at = next_attempt_at(self.clock.now(), b.attempts, self.cfg)
                await self.store.schedule_retry(b.id, at, "rate_limited")
                return
            except TelephonyError:
                now = self.clock.now()
                await self.store.complete_dial_reservation(
                    b.id,
                    item.owner,
                    started,
                    now,
                    "failed",
                    self.cfg.max_attempts_per_day,
                    RETRYABLE,
                    self.cfg.retry_base_minutes,
                )
                reservation_completed = True
                log.warning("dial failed borrower=%s", b.id)
                return
            except Exception:
                await self.store.cancel_dial_reservation(b.id, started)
                reservation_completed = True
                await self.store.schedule_retry(
                    b.id,
                    next_attempt_at(self.clock.now(), b.attempts, self.cfg),
                    "dispatcher_error",
                )
                log.warning("dial failed borrower=%s", b.id)
                return

            self.last_successful_dial = time.monotonic()
            await self.store.complete_dial_reservation(
                b.id,
                item.owner,
                started,
                self.clock.now(),
                result.outcome,
                self.cfg.max_attempts_per_day,
                RETRYABLE,
                self.cfg.retry_base_minutes,
            )
            reservation_completed = True
            log.info("call ended borrower=%s outcome=%s", b.id, result.outcome)
        finally:
            if reservation_at and not reservation_completed and not vendor_started:
                await self.store.cancel_dial_reservation(b.id, reservation_at)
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
    ) -> Optional[datetime]:
        while True:
            call_start = self.clock.now() + timedelta(seconds=DIAL_START_GUARD_S)
            if not within_calling_window(call_start, self.cfg):
                await self.store.reschedule_for_window(
                    borrower_id,
                    next_calling_window(call_start, self.cfg),
                    owner or None,
                )
                return None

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
                    await self.store.cancel_dial_reservation(
                        borrower_id, available_at
                    )
                    await self.store.reschedule_for_window(
                        borrower_id,
                        next_calling_window(call_start, self.cfg),
                        owner or None,
                    )
                    return None
                return available_at
            if status != "wait":
                return None

            wait_seconds = max(
                0.0,
                (available_at - self.clock.now()).total_seconds(),
            )
            self.slots.release()
            slot_held[0] = False
            await self.clock.sleep(wait_seconds)
            await self.slots.acquire()
            slot_held[0] = True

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
