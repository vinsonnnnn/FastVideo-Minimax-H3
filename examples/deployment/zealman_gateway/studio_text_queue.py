"""Per-account FIFO for bursty canvas text requests."""
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import secrets
import threading
import time

from fastapi import HTTPException


@dataclass
class Request:
    owner: str
    id: str = field(default_factory=lambda: secrets.token_hex(16))
    status: str = 'queued'
    created: float = field(default_factory=time.monotonic)
    done: threading.Event = field(default_factory=threading.Event)
    result: dict | None = None
    error: HTTPException | None = None


class TextQueue:
    def __init__(self, *, sleep=time.sleep, label='提示词'):
        self.label = label
        self.lock = threading.Lock()
        self.waiting = defaultdict(deque)
        self.requests = {}
        self.key_offsets = defaultdict(int)
        self.workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix='canvas-text')
        self.sleep = sleep

    def rotate_key(self, provider):
        keys = list(dict.fromkeys(filter(None, [provider.get('api_key'), *provider.get('api_keys', [])])))
        if len(keys) <= 1:
            return provider
        with self.lock:
            identifier = provider['id']
            offset = self.key_offsets[identifier]
            self.key_offsets[identifier] = (offset + 1) % len(keys)
        return {**provider, 'api_key': keys[offset % len(keys)]}

    def submit(self, owner, run):
        with self.lock:
            cutoff = time.monotonic() - 3600
            self.requests = {key: item for key, item in self.requests.items()
                             if not item.done.is_set() or item.created > cutoff}
            pending = self.waiting[owner]
            if len(pending) >= 12:
                raise HTTPException(429, f'此账号已有 12 条{self.label}请求，请等队列腾出位置')
            job = Request(owner)
            self.requests[job.id] = job
            pending.append((job, run))
            if len(pending) == 1:
                self.workers.submit(self.drain, owner)
        return job

    def drain(self, owner):
        while True:
            with self.lock:
                job, run = self.waiting[owner][0]
                job.status = 'running'
            try:
                for backoff in (2, 5, 12, None):
                    try:
                        job.result = run()
                        break
                    except HTTPException as error:
                        if error.status_code != 429 or backoff is None:
                            raise
                        with self.lock:
                            job.status = 'retrying'
                        self.sleep(min(30, max(backoff, int((error.headers or {}).get('Retry-After', '0')))))
                        with self.lock:
                            job.status = 'running'
            except HTTPException as error:
                job.error = error
            except Exception:
                job.error = HTTPException(502, f'本次{self.label}请求失败，请稍后重试')
            finally:
                with self.lock:
                    job.status = 'failed' if job.error else 'done'
                    pending = self.waiting[owner]
                    pending.popleft()
                    empty = not pending
                    if empty:
                        del self.waiting[owner]
                    job.done.set()
            if empty:
                return

    def status(self, owner, identifier):
        with self.lock:
            job = self.requests.get(identifier)
            if not job or job.owner != owner:
                raise HTTPException(404, f'{self.label}任务不存在或已过期')
            position = next((index for index, (item, _) in enumerate(self.waiting.get(owner, ())) if item is job), 0)
            return {'id': identifier, 'status': job.status, 'position': position,
                    'estimated_wait_seconds': position * 20, 'result': job.result,
                    'error': job.error.detail if job.error else None}
