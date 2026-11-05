"""Worker activation state, independent of task/role allocation."""
from copy import deepcopy
import random


class ActivationQueue:
    def __init__(self, workers=32, interval=20, seed=20261006, state=None):
        if state is None:
            order = list(range(1, workers + 1))
            random.Random(seed).shuffle(order)
            self.state = {'order': order, 'activated': [], 'slots': {str(w): 0 for w in order},
                          'remaining_delay': 0.0, 'interval': interval, 'pending_first_activation': None}
        else:
            self.state = deepcopy(state)
        self.remaining = self.state['remaining_delay']
        self.last = None
        self.paused = True

    def resume(self, now):
        self.last = now
        self.paused = False

    def tick(self, now):
        if not self.paused:
            self.remaining = max(0.0, self.remaining - max(0.0, now - self.last))
            self.last = now

    def pause(self, now):
        self.tick(now)
        self.paused = True

    def choose(self, busy, now, *, remaining_slots, required_workers=None, eligible_workers=None):
        self.tick(now)
        waiting = [w for w in self.state['order'] if w not in self.state['activated']]
        required = set(waiting) if required_workers is None else set(required_workers)
        if type(remaining_slots) is not int or remaining_slots < len(required):
            raise RuntimeError('INSUFFICIENT_SLOTS_FOR_REQUIRED_WORKERS')
        if not set(waiting) <= required <= set(self.state['order']):
            raise RuntimeError('INVALID_REQUIRED_WORKER_SET')
        if remaining_slots == 0:
            return None, False
        newly_activated = False
        if waiting and self.state.get('pending_first_activation') is None and self.remaining <= 1e-9:
            worker = waiting[0]
            self.state['activated'].append(worker)
            self.state['pending_first_activation'] = worker
            newly_activated = True
        else:
            free = [w for w in self.state['activated'] if w not in busy and (eligible_workers is None or w in eligible_workers or w in required)]
            # Do not spend a worker's required first-stage slot on another worker.
            if remaining_slots == len(required):
                free = [w for w in free if w in required]
            if not free:
                return None, False
            worker = min(free, key=lambda w: (self.state['slots'][str(w)], w))
        if worker in busy:
            raise RuntimeError('Activation queue selected a busy worker')
        self.state['slots'][str(worker)] += 1
        return worker, newly_activated

    def mark_started(self, worker, now):
        if self.state.get('pending_first_activation') != worker:
            raise RuntimeError('FIRST_ACTIVATION_ACK_MISMATCH')
        self.tick(now)
        self.state['pending_first_activation'] = None
        self.remaining = float(self.state['interval'])

    def snapshot(self, now):
        self.tick(now)
        result = deepcopy(self.state)
        result['remaining_delay'] = self.remaining
        return result


def verify_stage_activation(records, *, workers=32, interval=10, common=False, require_all=True):
    expected = set(range(1, workers + 1))
    if require_all and {r['worker'] for r in records if r.get('started') is not None} != expected:
        raise RuntimeError('STAGE_WORKER_COVERAGE_MISSING')
    first = sorted((r for r in records if r['first_activation']), key=lambda r:r['started_monotonic'])
    gaps = []
    if common:
        if len(first) != workers or {r['worker'] for r in first} != expected:
            raise RuntimeError('COMMON_FIRST_ACTIVATION_MISSING_OR_DUPLICATED')
        gaps = [b['started_monotonic']-a['started_monotonic'] for a,b in zip(first,first[1:])]
        if any(gap < interval-1e-7 for gap in gaps):
            raise RuntimeError('FIRST_ACTIVATION_INTERVAL_VIOLATION')
    elif first:
        raise RuntimeError('BRANCH_REACTIVATED_COMMON_WORKER')
    return {'state':'PASS_STAGE_WORKER_ACTIVATION','workers_started':len({r['worker'] for r in records if r.get('started') is not None}),
            'first_activation_count':len(first),'interval_seconds':interval,
            'minimum_first_start_gap_seconds':min(gaps) if gaps else None,
            'first_to_last_start_seconds':first[-1]['started_monotonic']-first[0]['started_monotonic'] if common else None}
