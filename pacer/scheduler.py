"""Scheduler: finds borrowers who are due and pushes them onto the dial queue.

Runs as N replicas (one per pacer pod) for high availability.
"""
import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime

from .clock import SimClock
from .compliance import within_calling_window
from .config import PacerConfig
from .store import Store

log = logging.getLogger("pacer.scheduler")


@dataclass
class QueueItem:
    borrower_id: int
    enqueued_at: datetime
    owner: str = ""


class Scheduler:
    def __init__(self, name: str, store: Store, queue: asyncio.Queue, clock: SimClock, cfg: PacerConfig):
        self.name = name
        self.store = store
        self.queue = queue
        self.clock = clock
        self.cfg = cfg

    async def tick(self) -> int:
        now = self.clock.now()
        if not within_calling_window(now, self.cfg):
            return 0
        if self.queue.qsize() >= self.cfg.queue_high_watermark:
            return 0
        due = await self.store.claim_due(
            now,
            self.cfg.max_attempts_per_day,
            self.cfg.batch_size,
            self.name,
            self.cfg.claim_lease_s,
        )
        for b in due:
            await self.queue.put(QueueItem(b.id, now, self.name))
        if due:
            log.info("%s enqueued %d borrowers (queue=%d)", self.name, len(due), self.queue.qsize())
        return len(due)

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("%s tick failed", self.name)
            try:
                await asyncio.wait_for(
                    stop.wait(),
                    timeout=self.cfg.scheduler_tick_s / self.clock.speed,
                )
            except asyncio.TimeoutError:
                pass
