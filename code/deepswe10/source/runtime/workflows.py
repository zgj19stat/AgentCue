"""Public work continuity and observable sleep reasons; never creates model work.

The worker chooses its next scope. The dispatcher may honor a committed choice
among existing tickets, but cannot turn a coverage gap into a synthetic ticket.
"""
import json
from collections import Counter

from delivery import OPERATIONS, PATCH_TYPES

SCHEMA = '''
CREATE TABLE IF NOT EXISTS next_work_requests(
 turn_id TEXT PRIMARY KEY, worker INTEGER, ticket_id TEXT, payload TEXT, state TEXT);
'''


def goal(c, work):
    import invitations as I
    spec = I.work_spec(c, work['id'])
    if spec.get('inventory_kind', '').startswith('repair-'):
        return 'repair'
    if work['target']:
        return 'component_verification'
    return spec.get('work_type')


def last_output(c, worker, current_turn=None):
    for row in c.execute('SELECT d.*,t.state AS turn_state FROM deliveries d JOIN turns t ON json_extract(d.payload,\'$.turn_id\')=t.id WHERE d.worker=? ORDER BY d.rowid DESC', (worker,)):
        payload = json.loads(row['payload'])
        if row['turn_state'] == 'COMMITTED' or payload['turn_id'] == current_turn:
            return {'task': row['task'], 'work_type': payload.get('task_type'), 'delivery': row['id']}
    return None


def initial_hint(b, c, tid):
    """Atomic advisory distribution across tasks; no role or exclusive task lock."""
    key = 'initial_task_hint_' + tid
    saved = b.meta(c, key)
    if saved:
        return saved
    tasks = list(b.meta(c, 'tasks'))
    assigned = Counter(json.loads(r[0])['task'] for r in c.execute("SELECT payload FROM events WHERE kind='INITIAL_TASK_HINT'"))
    task = min(tasks, key=lambda t: (assigned[t], tasks.index(t)))
    value = {'task': task, 'authority': 'advisory_public_coverage', 'exclusive': False,
             'instruction': 'Read this public task first. Inspect public scopes before choosing useful work; explain any switch. A hint is neither a task owner nor a claim of completion.'}
    b.put(c, key, value)
    b.event(c, 'INITIAL_TASK_HINT', dict(value, turn_id=tid))
    return value


def coverage(b, c):
    tasks = {t: {'task': t, 'published_work': 0, 'committed_work': 0,
                 'committed_by_function': {g: 0 for g in OPERATIONS}, 'forms': {},
                 'work_states': {}, 'candidate': None, 'public_task_read': False,
                 'early_reviews': 0} for t in b.meta(c, 'tasks')}
    for row in c.execute('SELECT task,state,COUNT(*) FROM work GROUP BY task,state'):
        tasks[row[0]]['work_states'][row[1]] = row[2]
    for row in c.execute('SELECT * FROM deliveries'):
        payload = json.loads(row['payload']); item = tasks[row['task']]
        item['published_work'] += 1
        state = c.execute('SELECT state FROM turns WHERE id=?', (payload['turn_id'],)).fetchone()
        if not state or state[0] != 'COMMITTED':
            continue
        item['committed_work'] += 1
        kind = payload.get('task_type')
        if kind in OPERATIONS:
            item['committed_by_function'][kind] += 1
        for result in payload['results']:
            form = result['type']; item['forms'][form] = item['forms'].get(form, 0) + 1
        if any(r['type'] == 'review' for r in payload['results']) and payload.get('candidate_existed_at_publication') is False:
            item['early_reviews'] += 1
    for row in c.execute("SELECT payload FROM events WHERE kind='SOURCE_READ'"):
        event = json.loads(row[0])
        if event.get('kind') == 'public_task' and event.get('task') in tasks:
            tasks[event['task']]['public_task_read'] = True
    for row in c.execute('SELECT * FROM designated'):
        tasks[row['task']]['candidate'] = {'delivery': row['delivery'], 'version': row['version'], 'patch_sha256': row['patch']}
    for item in tasks.values():
        item['coverage_state'] = 'PUBLIC_CANDIDATE_NOT_OFFICIAL_SCORE' if item['candidate'] else 'NO_CANDIDATE'
        item['requirement_completeness'] = 'unknown_requires_public_contract_review'
    return list(tasks.values())


def next_work_view(b, c, tid):
    import invitations as I
    import recovery
    worker = b.turn(c, tid)['worker']; previous = last_output(c, worker, tid)
    candidates = []
    for row in c.execute("SELECT * FROM work_tickets WHERE state='PENDING' ORDER BY rowid"):
        if not I.valid_for(b, c, row, worker):
            continue
        work = c.execute('SELECT * FROM work WHERE id=?', (row['work_id'],)).fetchone()
        ws = I.work_spec(c, work['id'])
        if I.scope_conflicts(b, c, work) or I.host_repair_waits(b, c, row) or not recovery.ticket_allowed(c, row, worker):
            continue
        kind = goal(c, work)
        candidates.append({'ticket_id': row['id'], 'work_id': work['id'], 'task': work['task'],
                           'work_type': kind, 'origin': 'host' if row['issuer'] is None else 'worker',
                           'same_function': bool(previous and kind and previous['work_type'] == kind),
                           'cross_task': bool(previous and previous['task'] != work['task']),
                           'expected_output': ws.get('expected_output', work['description'])[:600],
                           'inputs': ws.get('inputs', []), 'review_target': work['target']})
    candidates.sort(key=lambda x: (not (x['same_function'] and x['cross_task']), not x['same_function']))
    choice = c.execute('SELECT ticket_id,state FROM next_work_requests WHERE turn_id=?', (tid,)).fetchone()
    return {'previous_output': previous, 'existing_offers': candidates[:12], 'more_offers': len(candidates) > 12,
            'selected_offer': dict(choice) if choice else None,
            'instruction': 'After releasing or publishing current work, choose_next_ticket can request one existing offer for your next session. It does not claim, clone or transfer a ticket. For a new independent scope use propose plus coordinate continuation. Prefer suitable same-function work across tasks, without fixed roles or quotas. No suitable work means sleep.'}


def choose_next_ticket(b, c, tid, p):
    import invitations as I
    import recovery
    worker = b.turn(c, tid)['worker']
    if set(p) != {'action', 'ticket_id', 'reason', 'summary_use'}:
        raise ValueError('NEXT_TICKET_FIELDS')
    I.words(p['reason'], 'next_work.reason')
    if c.execute("SELECT 1 FROM work WHERE owner=? AND state='CLAIMED'", (worker,)).fetchone():
        raise ValueError('FINISH_OR_RELEASE_HELD_SCOPE_BEFORE_SWITCHING')
    if c.execute("SELECT 1 FROM work_tickets WHERE created_turn=? AND kind='continuation' AND state='PENDING'", (tid,)).fetchone():
        raise ValueError('ONE_NEXT_WORK_CHOICE: existing continuation already selected')
    productive = any(json.loads(r[0]).get('turn_id') == tid for r in c.execute("SELECT payload FROM events WHERE kind IN ('DELIVERY','SOURCE_READ')"))
    productive |= any(json.loads(r[0]).get('tool') == 'coding' for r in c.execute("SELECT request FROM journal WHERE turn_id=? AND state='DONE'", (tid,)))
    if not productive:
        raise ValueError('CONTINUATION_REQUIRES_RECORDED_WORK')
    ticket = c.execute("SELECT * FROM work_tickets WHERE id=? AND state='PENDING'", (p['ticket_id'],)).fetchone()
    if not ticket or not I.valid_for(b, c, ticket, worker) or not recovery.ticket_allowed(c, ticket, worker):
        raise ValueError('NEXT_TICKET_NOT_ELIGIBLE')
    work = c.execute('SELECT * FROM work WHERE id=?', (ticket['work_id'],)).fetchone()
    if I.scope_conflicts(b, c, work) or I.host_repair_waits(b, c, ticket):
        raise ValueError('NEXT_TICKET_DEPENDENCY_WAIT')
    use = p['summary_use']; core = json.loads(b.turn(c, tid)['core'])
    if not isinstance(use, dict) or use.get('status') not in ('used', 'considered_not_used', 'single_option', 'unavailable'):
        raise ValueError('SUMMARY_CHOICE_REQUIRED')
    if (core is None) != (use['status'] == 'unavailable') or (core and use.get('version') != core['version']):
        raise ValueError('PINNED_SUMMARY_AVAILABILITY_MISMATCH')
    I.words(use.get('reason'), 'summary_use.reason')
    previous = last_output(c, worker, tid)
    payload = dict(p, work_id=work['id'], task=work['task'], work_type=goal(c, work), previous_output=previous)
    c.execute('INSERT OR REPLACE INTO next_work_requests VALUES(?,?,?,?,?)', (tid, worker, ticket['id'], json.dumps(payload), 'PENDING_COMMIT'))
    b.event(c, 'NEXT_WORK_SELECTED', dict(payload, turn_id=tid, worker=worker))
    return {'ticket_id': ticket['id'], 'work_id': work['id'], 'state': 'PENDING_COMMIT',
            'reservation': False, 'new_ticket_created': False, 'automatic_wake': False}


def close_choice(c, tid, state, final_status):
    ticket = c.execute('SELECT k.state FROM next_work_requests n JOIN work_tickets k ON k.id=n.ticket_id WHERE n.turn_id=?', (tid,)).fetchone()
    choice_state = 'AVAILABLE' if ticket and ticket[0] == 'PENDING' else 'STALE'
    c.execute('UPDATE next_work_requests SET state=? WHERE turn_id=?',
              (choice_state if state == 'COMMITTED' and final_status == 'continue' else 'CLOSED', tid))


def preferences(c):
    # A failed issuer cannot influence admission even if capture bypassed finish_turn.
    return {(r['worker'], r['ticket_id']) for r in c.execute("SELECT n.* FROM next_work_requests n JOIN turns t ON t.id=n.turn_id JOIN work_tickets k ON k.id=n.ticket_id WHERE n.state='AVAILABLE' AND t.state='COMMITTED' AND k.state='PENDING'")}


def report(b, parent_turn_ids=()):
    """Cumulative and branch-only work counts; separate failed-session effects."""
    parent = set(parent_turn_ids)
    with b.connect() as c:
        states = dict(c.execute('SELECT id,state FROM turns'))
        cumulative = Counter(); owned = Counter(); forms = Counter(); retained = Counter()
        transitions = Counter(); previous = {}; early = 0; peer_input_adoptions = 0; peer_work_pairs = 0
        for row in c.execute('SELECT * FROM deliveries ORDER BY rowid'):
            p = json.loads(row['payload']); kind = p.get('task_type'); turn = p['turn_id']
            if states.get(turn) != 'COMMITTED':
                retained[states.get(turn, 'UNKNOWN')] += 1
                continue
            cumulative[kind] += 1
            old = previous.get(row['worker'])
            if turn not in parent:
                owned[kind] += 1
                forms.update((kind + '/' + r['type']) for r in p['results'])
                peers = set()
                for ref in p.get('inputs', []):
                    author = c.execute('SELECT worker FROM deliveries WHERE id=?', (ref['id'],)).fetchone()
                    if author and author[0] != row['worker']:
                        peer_input_adoptions += 1; peers.add(author[0])
                peer_work_pairs += len(peers)
                if old and old['turn'] != turn:
                    transitions['cross_session'] += 1
                    if old['kind'] == kind:
                        transitions['same_function_cross_session'] += 1
                        if old['task'] != row['task']:
                            transitions['same_function_cross_session_cross_task'] += 1
                if any(r['type'] == 'review' for r in p['results']) and p.get('candidate_existed_at_publication') is False:
                    early += 1
            previous[row['worker']] = {'turn': turn, 'task': row['task'], 'kind': kind}
        origins = Counter(); ticket_states = Counter(); offers = Counter()
        for row in c.execute('SELECT * FROM work_tickets'):
            if row['created_turn'] and row['created_turn'] not in parent:
                offers[row['kind']] += 1
                ticket_states[row['kind'] + '/' + row['state']] += 1
            if row['consumed_turn'] and row['consumed_turn'] not in parent and states.get(row['consumed_turn']) == 'COMMITTED':
                origins['host' if row['issuer'] is None else 'worker_' + row['kind']] += 1
        from delivery import RULE_VERSION
        return {'schema': 'workflows-report-v2', 'classification_version': RULE_VERSION,
                'committed_work_cumulative': {g: cumulative[g] for g in OPERATIONS},
                'committed_work_new': {g: owned[g] for g in OPERATIONS}, 'new_forms_by_function': dict(forms),
                'retained_noncommitted_publications': dict(retained), 'new_transitions': dict(transitions),
                'new_early_reviews': early, 'new_committed_admission_origins': dict(origins),
                'new_declared_peer_input_adoptions': peer_input_adoptions, 'new_direct_peer_work_pairs': peer_work_pairs,
                'semantic_input_use_verified': False,
                'new_worker_offers_by_kind': dict(offers), 'new_worker_ticket_states': dict(ticket_states),
                'coverage': coverage(b, c), 'official_score': None,
                'interpretation': 'One primary goal per delivered work. Forms may overlap. COMMITTED work statistics exclude failed-session effects; published effects remain in the latent observation model. No semantic correctness or task completeness inferred.'}


def dispatch_evidence(b, busy, plan, *, activated, slots_left, summary_wait=False):
    import invitations as I
    import recovery
    pending = []; idle = []
    with b.connect() as c:
        bound = {r[0] for r in c.execute("SELECT recipient FROM work_tickets WHERE state IN ('RESERVED','ACTIVE')")}
        idle = sorted(set(activated) - set(busy) - bound)
        for row in c.execute("SELECT * FROM work_tickets WHERE state='PENDING'"):
            work = c.execute('SELECT * FROM work WHERE id=?', (row['work_id'],)).fetchone()
            ready = [w for w in idle if I.ready_for(b, c, row, w)]
            why = []
            issuer = c.execute('SELECT state FROM turns WHERE id=?', (row['created_turn'],)).fetchone() if row['created_turn'] else None
            if issuer and issuer[0] == 'RUNNING': why.append('issuer_not_committed')
            if recovery.failed_scope(c, row['work_id']): why.append('failed_scope_terminal')
            if I.scope_conflicts(b, c, work): why.append('overlapping_write_scope')
            if I.host_repair_waits(b, c, row): why.append('peer_repair_in_progress')
            if not ready and not why: why.append('no_currently_available_eligible_recipient')
            pending.append({'ticket_id': row['id'], 'work_id': work['id'], 'task': work['task'],
                            'ready_idle_workers': ready, 'waiting_reasons': why})
        unoffered = [r[0] for r in c.execute("SELECT id FROM work w WHERE state IN ('OPEN','BLOCKED','CLAIMED') AND NOT EXISTS (SELECT 1 FROM work_tickets k WHERE k.work_id=w.id AND k.state IN ('PENDING','RESERVED','ACTIVE'))")]
        tasks = coverage(b, c)
    ready_ids = [p['ticket_id'] for p in pending if p['ready_idle_workers']]
    if slots_left <= 0: reason = 'BUDGET_DRAIN'
    elif len(activated) < 32: reason = 'INITIAL_ACTIVATION'
    elif ready_ids and not plan: reason = 'READY_WORK_NOT_PLANNED'
    elif plan: reason = 'READY_WORK_DISPATCHING'
    elif pending: reason = 'DEPENDENCY_OR_RECIPIENT_WAIT'
    elif summary_wait: reason = 'SUMMARY_DRAIN'
    elif unoffered: reason = 'UNFINISHED_WORK_WITHOUT_OFFER'
    else: reason = 'NO_EXECUTABLE_OFFER_COMPLETENESS_UNKNOWN'
    return {'reason': reason, 'idle_workers': idle, 'pending': pending, 'ready_idle_ticket_ids': ready_ids,
            'unfinished_without_offer': unoffered, 'coverage': tasks,
            'no_candidate_tasks': [t['task'] for t in tasks if not t['candidate']],
            'official_task_completion': 'unknown', 'automatic_work_creation': False}
