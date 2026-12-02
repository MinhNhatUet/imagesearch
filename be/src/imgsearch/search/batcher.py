"""Query-encoder batching worker (search.service)."""
from __future__ import annotations

import queue
import threading
from .service_common import CACHE_SIZE, MAX_BATCH
from collections import OrderedDict
from concurrent.futures import Future


class Batcher:
    """Runs `encode(list[str])` on one thread, batching the queries that queued up meanwhile."""

    def __init__(self, encode, max_batch: int = MAX_BATCH, threads: int | None = None, workers: int = 1):
        self.encode = encode
        self.max_batch = max_batch
        self.threads = threads
        self.pending: queue.Queue = queue.Queue()
        self.cache: OrderedDict[str, list[float]] = OrderedDict()
        self.inflight: dict[str, Future] = {}
        self.abandoned: set[str] = set()
        self.lock = threading.Lock()
        for _ in range(workers):  # `encode` must be safe to call from several threads when workers > 1
            threading.Thread(target=self._loop, daemon=True).start()

    def submit(self, text: str) -> Future:
        with self.lock:
            if text in self.cache:
                self.cache.move_to_end(text)
                done: Future = Future()
                done.set_result(self.cache[text])
                return done
            if text in self.inflight:
                return self.inflight[text]
            future = self.inflight[text] = Future()
        self.pending.put(text)
        return future

    def cached(self, text: str) -> bool:
        with self.lock:
            return text in self.cache

    def backlog(self) -> int:
        return self.pending.qsize()

    def abandon(self, text: str) -> None:
        """The caller stopped waiting; skip the work if it has not started."""
        with self.lock:
            if text in self.inflight:
                self.abandoned.add(text)

    def _take(self, text: str, batch: list[str]) -> None:
        with self.lock:
            if text in self.abandoned:
                self.abandoned.discard(text)
                self.inflight.pop(text).cancel()
                return
        batch.append(text)

    def _loop(self) -> None:
        if self.threads:
            try:  # PyTorch encoders only; the ONNX ones take their thread count themselves (no torch on Heroku)
                import torch
                torch.set_num_threads(self.threads)  # applies to this worker's parallel regions
            except ImportError:
                pass
        while True:
            batch: list[str] = []
            self._take(self.pending.get(), batch)
            while len(batch) < self.max_batch:
                try:
                    self._take(self.pending.get_nowait(), batch)
                except queue.Empty:
                    break
            if not batch:
                continue
            try:
                vectors = [v.tolist() for v in self.encode(batch)]
                error = None
            except Exception as exc:  # keep the worker alive; callers see the failure
                vectors, error = [None] * len(batch), exc
            with self.lock:
                for text, vector in zip(batch, vectors):
                    self.abandoned.discard(text)
                    future = self.inflight.pop(text)
                    if error is None:
                        self.cache[text] = vector
                        if len(self.cache) > CACHE_SIZE:
                            self.cache.popitem(last=False)
                        future.set_result(vector)
                    else:
                        future.set_exception(error)
