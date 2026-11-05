"""FIFO admission for the one controller's shared-board connections.

SQLite still enforces transactions and cross-process exclusion. No action retry,
budget extension, or model scheduling policy lives here.
"""
from collections import deque
from contextlib import contextmanager
import inspect
import json
import os
from pathlib import Path
import sqlite3
import threading
import time


class Gate:
    def __init__(self):
        self.condition = threading.Condition()
        self.queue = deque()
        self.owner = None

    def acquire(self, identity, deadline):
        token = object()
        with self.condition:
            if self.owner and self.owner['thread_ident'] == threading.get_ident():
                raise RuntimeError('NESTED_BOARD_CONNECTION')
            self.queue.append(token)
            try:
                while self.owner is not None or self.queue[0] is not token:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('BOARD_CONNECTION_QUEUE_TIMEOUT owner=' + json.dumps(self.owner))
                    self.condition.wait(remaining)
                self.queue.popleft()
                self.owner = identity
            except BaseException:
                if token in self.queue:
                    self.queue.remove(token)
                self.condition.notify_all()
                raise

    def release(self):
        with self.condition:
            self.owner = None
            self.condition.notify_all()


_registry = {}
_registry_lock = threading.Lock()


def gate_for(path):
    key = (os.getpid(), str(Path(path).resolve()))
    with _registry_lock:
        return _registry.setdefault(key, Gate())


def audit(path, event):
    line = (json.dumps(dict(at=time.time(), **event), ensure_ascii=False) + '\n').encode()
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        written = os.write(fd, line)
        if written != len(line):
            raise OSError('SHORT_BOARD_CONNECTION_AUDIT_WRITE')
    finally:
        os.close(fd)


@contextmanager
def connection(board, timeout=60.0):
    started = time.monotonic()
    deadline = started + timeout
    frame = inspect.currentframe().f_back
    # contextlib enters the generator; the caller above __enter__ owns the scope.
    frame = frame.f_back
    identity = {'pid': os.getpid(), 'thread_ident': threading.get_ident(),
                'native_thread_id': threading.get_native_id(),
                'call_id': getattr(board, 'call', None),
                'caller': Path(frame.f_code.co_filename).name + ':' + str(frame.f_lineno),
                'function': frame.f_code.co_name}
    del frame
    gate = gate_for(board.db)
    log = Path(board.root).parent / 'sqlite_access.jsonl'
    try:
        gate.acquire(identity, deadline)
    except BaseException as exc:
        audit(log, dict(event='queue_failed', **identity, elapsed=time.monotonic()-started,
                        error_type=type(exc).__name__, error=str(exc)))
        raise
    acquired = time.monotonic()
    c = None
    outcome = 'committed'
    failure = {}
    try:
        audit(log, dict(event='acquired', **identity, wait_seconds=acquired-started))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('BOARD_CONNECTION_QUEUE_TIMEOUT')
        c = sqlite3.connect(board.db, timeout=remaining)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        # Preserve sqlite3 context-manager commit/rollback semantics, then close.
        with c:
            yield c
    except BaseException as exc:
        outcome = 'rolled_back_or_not_started'
        failure = {'error_type': type(exc).__name__, 'error': str(exc),
                   'sqlite_errorcode': getattr(exc, 'sqlite_errorcode', None)}
        raise
    finally:
        try:
            if c is not None:
                c.close()
            audit(log, dict(event='released', **identity, outcome=outcome,
                            hold_seconds=time.monotonic()-acquired, **failure))
        finally:
            gate.release()
