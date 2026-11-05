"""Isolate verified session failures while retaining history, effects and usage."""
import hashlib
import json
import math
import time
from pathlib import Path
from common import digest, sha

REASON = 'INSUFFICIENT_REMAINING_SESSION_TIME_NO_SEND'
TIMEOUT_REASON = 'VERIFIED_SESSION_DEADLINE_EXPIRED_NO_REPLAY'
JOURNAL_REASON = 'VERIFIED_JOURNAL_ADMISSION_FAILURE_NO_REPLAY'
SCHEMA = '''CREATE TABLE IF NOT EXISTS technical_incidents(
 id TEXT PRIMARY KEY, worker INTEGER, state TEXT, evidence TEXT, evidence_sha256 TEXT);'''


def preserve_pending(history, harness):
    """Save control-RPC notifications without running or answering old tool calls."""
    import copy
    retained=copy.deepcopy(history)
    retained['operator_preserved_pending_messages']=copy.deepcopy(getattr(harness,'pending',[]))
    return retained


def evidence_names(proof):
    names={'native_history_failed.json','request_gate_failure.json'}
    if proof.get('schema')=='verified-provider-terminal-session-v1':
        for row in validate_transport(proof,proof['worker'],proof['session']):
            prefix='provider_responses/'+hashlib.sha256(row['key'].encode()).hexdigest()
            names.update(prefix+'/'+name for name in ('response.bin','receipt.json'))
    return names


def validate_transport(proof, worker, tid):
    provider=proof.get('schema')=='verified-provider-terminal-session-v1'
    timeout=proof.get('schema')=='verified-session-timeout-v1'
    if (proof.get('schema') not in ('unsent-deadline-session-v1','verified-provider-terminal-session-v1','verified-session-timeout-v1')
        or proof.get('worker') != worker or proof.get('session') != tid
        or proof.get('closed') is not False
        or type(proof.get('unknown_effects')) is not int
        or proof['unknown_effects']<0
        or proof['unknown_effects'] != proof.get('isolatable_unknown_effects',0)
        or proof.get('operator_turn_replays') != 0
        or proof.get('active_request_keys') != [] or proof.get('waiting_request_keys') != []):
        raise RuntimeError('TECHNICAL_TRANSPORT_UNSETTLED')
    rows = proof.get('requests', [])
    refused = []
    if timeout:
        deadline=proof.get('session_deadline_epoch');observed=proof.get('observed_unix')
        if (proof.get('reason')!=TIMEOUT_REASON or proof.get('timeout_error')!='WORK_TURN_TIMEOUT'
            or any(type(x) not in (int,float) or not math.isfinite(x) for x in (deadline,observed))
            or observed<deadline):
            raise RuntimeError('TECHNICAL_SESSION_TIMEOUT_NOT_VERIFIED')
    if not rows and not timeout:
        raise RuntimeError('TECHNICAL_TRANSPORT_PROOF_MISSING')
    for row in rows:
        if row.get('worker') != worker or row.get('session') != tid:
            raise RuntimeError('TECHNICAL_TRANSPORT_IDENTITY_MISMATCH')
        if timeout and row.get('deadline')!=deadline:
            raise RuntimeError('TECHNICAL_SESSION_DEADLINE_MISMATCH')
        if row.get('state') == 'COMPLETE' and type(row.get('attempts')) is int and row['attempts'] >= 1:
            continue
        if timeout:
            if (row.get('state')=='TERMINAL' and row.get('attempts')==0
                and row.get('http_write_started_monotonic') is None
                and row.get('blocked_before_send_reason') in (REASON,'SESSION_ABORTED_NO_SEND')
                and row.get('failure_reason')==row.get('blocked_before_send_reason')):
                continue
            raise RuntimeError('TECHNICAL_TIMEOUT_TRANSPORT_UNSETTLED')
        if provider:
            from response_evidence import local_terminal,local_unknown
            if (row.get('state')=='TERMINAL' and row.get('attempts')==0
                and row.get('blocked_before_send_reason')=='SESSION_ABORTED_NO_SEND'
                and row.get('http_write_started_monotonic') is None):
                continue  # Cancellation is not itself evidence of a provider fault.
            if (row.get('state')=='TERMINAL' and type(row.get('attempts')) is int and row['attempts']>=1
                and row.get('http_write_started_monotonic') is not None
                and local_terminal(row.get('response_evidence',{}))):
                refused.append(row)
                continue
            if (row.get('state')=='UNKNOWN' and type(row.get('attempts')) is int and row['attempts']>=1
                and row.get('http_write_started_monotonic') is not None
                and row.get('model_response_quarantined') is True
                and row.get('unsettled_usage_reservation',{}).get('refunded') is False
                and row['unsettled_usage_reservation'].get('usage_complete') is False
                and type(row['unsettled_usage_reservation'].get('input_admission_estimate')) is int
                and row['unsettled_usage_reservation']['input_admission_estimate']>=0
                and type(row['unsettled_usage_reservation'].get('output_token_reservation')) is int
                and 0<row['unsettled_usage_reservation']['output_token_reservation']<=32768
                and local_unknown(row.get('response_evidence',{}))):
                refused.append(row)
                continue
            raise RuntimeError('TECHNICAL_PROVIDER_TERMINAL_NOT_VERIFIED')
        if (row.get('state') == 'TERMINAL' and row.get('attempts') == 0
            and row.get('blocked_before_send_reason') == REASON and row.get('failure_reason') == REASON
            and row.get('http_write_started_monotonic') is None):
            refused.append(row)
            continue
        raise RuntimeError('TECHNICAL_TRANSPORT_NOT_PROVEN_UNSENT')
    if not refused and not timeout:
        raise RuntimeError('TECHNICAL_DEADLINE_REJECTION_MISSING')
    return refused


def settled_record(record):
    return (record['state'] == 'TECHNICAL_FAILED'
            and record.get('failure_kind') in ('local_unsent_deadline','local_session_timeout','verified_provider_terminal','isolated_transport_unknown','verified_journal_admission_failure')
            and record.get('technical_disposition') == 'SESSION_FAILED'
            and bool(record.get('technical_incident_sha256')))


def failed_scope(c, wid):
    return any(wid in json.loads(r[0])['work_ids'] for r in c.execute(
        "SELECT evidence FROM technical_incidents WHERE state='SESSION_FAILED'"))


def capture(b, record, proof, evidence_files, workspace_rows):
    tid, worker = record['id'], record['worker']
    validate_transport(proof, worker, tid)
    if any(row['state'] != 'SAVED' for row in workspace_rows):
        raise RuntimeError('TECHNICAL_UNSAVED_WORKSPACE')
    if set(evidence_files) != evidence_names(proof):
        raise RuntimeError('TECHNICAL_EVIDENCE_FILES_REQUIRED')
    directory = b.root.parent / 'turns' / tid
    for name, expected in evidence_files.items():
        if sha(directory / name) != expected:
            raise RuntimeError('TECHNICAL_EVIDENCE_FILE_CHANGED')
    history = json.loads((directory / 'native_history_failed.json').read_text())
    turns = history['thread']['turns']
    if (history['thread']['id'] != record['native_thread_id']
        or [x['id'] for x in turns] != record['prior_native_turn_ids'] + [record['native_turn_id']]
        or turns[-1].get('status') not in ('failed', 'interrupted')):
        raise RuntimeError('TECHNICAL_NATIVE_HISTORY_NOT_TERMINAL')
    if json.loads((directory / 'request_gate_failure.json').read_text()) != proof:
        raise RuntimeError('TECHNICAL_TRANSPORT_FILE_MISMATCH')
    if proof['schema']=='verified-provider-terminal-session-v1':
        from response_evidence import verify_files
        for row in validate_transport(proof,worker,tid):
            verify_files(directory/'provider_responses'/hashlib.sha256(row['key'].encode()).hexdigest(),row['response_evidence'])
    with b.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        if proof.get('schema')=='verified-session-timeout-v1':
            turn_deadline=c.execute('SELECT deadline FROM turns WHERE id=?',(tid,)).fetchone()
            if (not turn_deadline or turn_deadline[0]!=proof['session_deadline_epoch']
                or record.get('session_deadline_epoch')!=proof['session_deadline_epoch']
                or b.clock()<proof['session_deadline_epoch']):
                raise RuntimeError('TECHNICAL_SESSION_DEADLINE_MISMATCH')
        previous = c.execute('SELECT * FROM technical_incidents WHERE id=?', (tid,)).fetchone()
        if previous:
            saved = json.loads(previous['evidence'])
            if (previous['worker'] != worker or saved['native_turn_id'] != record['native_turn_id']
                or saved['transport'] != proof or saved['evidence_files'] != evidence_files):
                raise RuntimeError('TECHNICAL_CAPTURE_IDENTITY_MISMATCH')
            return previous['evidence_sha256']
        turn = c.execute('SELECT worker,state FROM turns WHERE id=?', (tid,)).fetchone()
        if not turn or turn['worker'] != worker or turn['state'] != 'RUNNING':
            raise RuntimeError('TECHNICAL_ACTIVE_TURN_REQUIRED')
        if c.execute("SELECT 1 FROM journal WHERE turn_id=? AND state!='DONE'", (tid,)).fetchone():
            raise RuntimeError('TECHNICAL_UNKNOWN_TOOL_EFFECT')
        operations = [dict(x) for x in c.execute('SELECT * FROM journal WHERE turn_id=? ORDER BY rowid', (tid,))]
        held = [dict(x) for x in c.execute("SELECT * FROM work WHERE owner=? AND state='CLAIMED'", (worker,))]
        work_ids = {x['id'] for x in held}
        aid = record.get('admission_ticket')
        if aid:
            work_ids.add(aid['work_id'])
        work_ids.update(x[0] for x in c.execute("SELECT id FROM work WHERE issuer_turn=? AND state='OPEN'", (tid,)))
        payload = dict(attempt=tid, worker=worker, arm=b.meta(c, 'arm'),
            native_turn_id=record['native_turn_id'], native_thread_id=record['native_thread_id'],
            prior_native_turn_ids=record['prior_native_turn_ids'], transport=proof,
            evidence_files=evidence_files, workspace_rows=workspace_rows,
            journal_sha256=digest(operations), journal_calls=len(operations),
            held_work=held, work_ids=sorted(work_ids), created_unix=time.time())
        h = digest(payload)
        c.execute('INSERT INTO technical_incidents VALUES(?,?,?,?,?)',
                  (tid, worker, 'SESSION_FAILED', json.dumps(payload), h))
        c.execute("UPDATE turns SET state='TECHNICAL_FAILED' WHERE id=?", (tid,))
        c.execute("UPDATE work SET state='TECHNICAL_FAILED',owner=NULL,lease=NULL WHERE owner=? AND state='CLAIMED'", (worker,))
        if aid:
            c.execute("UPDATE work SET state='TECHNICAL_FAILED',owner=NULL,lease=NULL WHERE id=? AND state IN ('OPEN','BLOCKED')", (aid['work_id'],))
        for wid in work_ids:
            c.execute("UPDATE work_tickets SET state='CANCELLED',closure='failed_original_scope' WHERE work_id=? AND state='PENDING'", (wid,))
        c.execute("UPDATE work SET state='CANCELLED_FAILED_ISSUER' WHERE issuer_turn=? AND state='OPEN'", (tid,))
        import invitations
        import workflows
        invitations.close(b, c, tid, 'technical_failed', technical=True)
        workflows.close_choice(c, tid, 'TECHNICAL_FAILED', 'technical_failed')
        b.event(c, 'TECHNICAL_SESSION_FAILED', dict(turn_id=tid, worker=worker,
            incident_sha256=h, effective_increment=0,
            reason=('ISOLATED_MODEL_RESPONSE_UNKNOWN' if any(r['state']=='UNKNOWN' for r in proof['requests'])
                    else 'VERIFIED_PROVIDER_TERMINAL' if proof['schema']=='verified-provider-terminal-session-v1'
                    else TIMEOUT_REASON if proof['schema']=='verified-session-timeout-v1' else REASON),
            replay_allowed=False))
        return h


def audit(b):
    with b.connect() as c:
        rows = [dict(x) for x in c.execute('SELECT * FROM technical_incidents ORDER BY rowid')]
        for row in rows:
            payload = json.loads(row['evidence'])
            if row['state'] != 'SESSION_FAILED' or digest(payload) != row['evidence_sha256']:
                raise RuntimeError('TECHNICAL_EVIDENCE_CHANGED')
            turn = c.execute('SELECT state,worker FROM turns WHERE id=?', (row['id'],)).fetchone()
            if not turn or turn['state'] != 'TECHNICAL_FAILED' or turn['worker'] != row['worker']:
                raise RuntimeError('TECHNICAL_ATTEMPT_LEDGER_MISMATCH')
            if payload.get('failure_kind') == 'verified_journal_admission_failure':
                validate_journal_failure(payload['transport'], row['worker'], row['id'])
                if len(payload['evidence_files']) != 1:
                    raise RuntimeError('JOURNAL_FAILURE_EXACT_EVIDENCE_REQUIRED')
                proof_path=b.root.parent/'turns'/row['id']/next(iter(payload['evidence_files']))
                if json.loads(proof_path.read_text()) != payload['transport']:
                    raise RuntimeError('JOURNAL_FAILURE_PROOF_PAYLOAD_MISMATCH')
                if c.execute('SELECT 1 FROM journal WHERE call_id=?', (row['id']+'/'+payload['transport']['call_id'],)).fetchone():
                    raise RuntimeError('FAILED_ADMISSION_CALL_BECAME_DURABLE')
            else:
                validate_transport(payload['transport'], row['worker'], row['id'])
            operations = [dict(x) for x in c.execute('SELECT * FROM journal WHERE turn_id=? ORDER BY rowid', (row['id'],))]
            if any(x['state'] != 'DONE' for x in operations) or digest(operations) != payload['journal_sha256']:
                raise RuntimeError('TECHNICAL_TOOL_EVIDENCE_CHANGED')
            for name, expected in payload['evidence_files'].items():
                if sha(b.root.parent / 'turns' / row['id'] / name) != expected:
                    raise RuntimeError('TECHNICAL_EVIDENCE_FILE_CHANGED')
        if c.execute("SELECT 1 FROM turns t WHERE t.state='TECHNICAL_FAILED' AND NOT EXISTS (SELECT 1 FROM technical_incidents i WHERE i.id=t.id AND i.state='SESSION_FAILED')").fetchone():
            raise RuntimeError('UNRESOLVED_TECHNICAL_FAILURE')
        return dict(state='PASS_TECHNICAL_FAILURE_AUDIT', session_failures=len(rows),
                    unresolved=0, operator_replays=0)


def validate_journal_failure(proof, worker, tid):
    """A separate post-stop host failure proof; never impersonates transport.

    These claims are additionally checked against the frozen/live databases and
    original native history by session_continuation before any mutation.
    """
    if (proof.get('schema') != 'verified-journal-admission-failure-v1'
        or proof.get('reason') != JOURNAL_REASON or proof.get('worker') != worker
        or proof.get('session') != tid or proof.get('failed_phase') != 'RESERVE_COMMIT'
        or proof.get('journal_call_absent') is not True or proof.get('tool_dispatched') is not False
        or proof.get('native_status') not in ('interrupted', 'failed')
        or proof.get('old_gate_closed') is not True or proof.get('unknown_effects') != 0
        or proof.get('active_request_keys') != [] or proof.get('waiting_request_keys') != []
        or proof.get('operator_turn_replays') != 0):
        raise RuntimeError('JOURNAL_ADMISSION_FAILURE_NOT_PROVEN')
    original=proof.get('original_error', {})
    if (original.get('type') != 'sqlite3.OperationalError' or original.get('message') != 'database is locked' or 'sqlite_errorcode' not in original
        or original.get('sqlite_errorcode') not in (None,5)
        or not isinstance(original.get('traceback_sha256'),str) or len(original['traceback_sha256']) != 64):
        raise RuntimeError('JOURNAL_FAILURE_ORIGINAL_ERROR_REQUIRED')
    reproduction=proof.get('commit_failure_reproduction', {})
    if reproduction.get('sqlite_errorcode') != 5 or reproduction.get('phase') != 'COMMIT' or not reproduction.get('receipt_sha256'):
        raise RuntimeError('JOURNAL_FAILURE_REPRODUCTION_REQUIRED')
    if proof.get('native_turn_ids') != proof.get('prior_native_turn_ids', [])+[proof.get('native_turn_id')]:
        raise RuntimeError('JOURNAL_FAILURE_NATIVE_PREFIX')
    request = proof.get('request', {})
    try: body = json.loads(request['raw'])
    except (KeyError, ValueError, TypeError): raise RuntimeError('JOURNAL_FAILURE_REQUEST_REQUIRED') from None
    if request.get('tool') != 'shared_board' or body.get('action') != 'claim' or body.get('work_id') != proof.get('work_id'):
        raise RuntimeError('JOURNAL_FAILURE_EXACT_CLAIM_REQUIRED')
    if not all(isinstance(proof.get(k), str) and proof[k] for k in ('call_id','work_id','ticket_id','native_thread_id','native_turn_id')):
        raise RuntimeError('JOURNAL_FAILURE_IDENTITIES_REQUIRED')
    for request in proof.get('requests', []):
        if request.get('worker') != worker or request.get('session') != tid:
            raise RuntimeError('JOURNAL_FAILURE_TRANSPORT_IDENTITY')
        if request.get('state') == 'COMPLETE' and type(request.get('attempts')) is int and request['attempts'] >= 1:
            continue
        if (request.get('state') == 'TERMINAL' and request.get('attempts') == 0
            and request.get('http_write_started_monotonic') is None
            and request.get('blocked_before_send_reason') == 'SESSION_ABORTED_NO_SEND'):
            continue
        raise RuntimeError('JOURNAL_FAILURE_TRANSPORT_UNSETTLED')
    if not proof.get('requests'): raise RuntimeError('JOURNAL_FAILURE_TRANSPORT_MISSING')
    return proof


def settle_journal_failure(b, record, proof, evidence_files, workspace_rows):
    """Close exactly the proven old scope, preserving already committed effects."""
    tid, worker = record['id'], record['worker']
    validate_journal_failure(proof, worker, tid)
    if record['state'] != 'TECHNICAL_FAILED' or record.get('native_turn_id') != proof['native_turn_id']:
        raise RuntimeError('JOURNAL_FAILURE_RECORD_MISMATCH')
    if len(evidence_files) != 1 or any(r['state'] != 'SAVED' for r in workspace_rows):
        raise RuntimeError('JOURNAL_FAILURE_PRESERVATION_REQUIRED')
    for name, expected in evidence_files.items():
        path = Path(name)
        if path.is_absolute() or '..' in path.parts or sha(b.root.parent/'turns'/tid/path) != expected:
            raise RuntimeError('JOURNAL_FAILURE_EVIDENCE_CHANGED')
        if json.loads((b.root.parent/'turns'/tid/path).read_text()) != proof:
            raise RuntimeError('JOURNAL_FAILURE_PROOF_PAYLOAD_MISMATCH')
    with b.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute('SELECT 1 FROM technical_incidents WHERE id=?', (tid,)).fetchone():
            raise RuntimeError('JOURNAL_FAILURE_ALREADY_SETTLED_NO_REPLAY')
        turn = c.execute('SELECT * FROM turns WHERE id=?', (tid,)).fetchone()
        if not turn or turn['worker'] != worker or turn['state'] != 'TECHNICAL_FAILED':
            raise RuntimeError('JOURNAL_FAILURE_LEDGER_MISMATCH')
        if c.execute("SELECT 1 FROM turns WHERE state IN ('RUNNING','RESERVED','DISPATCHING')").fetchone() or c.execute("SELECT 1 FROM journal WHERE state!='DONE'").fetchone():
            raise RuntimeError('JOURNAL_FAILURE_REQUIRES_COMPLETE_DRAIN')
        if c.execute('SELECT 1 FROM journal WHERE call_id=?', (tid+'/'+proof['call_id'],)).fetchone():
            raise RuntimeError('FAILED_ADMISSION_CALL_ALREADY_EXISTS')
        work = c.execute('SELECT * FROM work WHERE id=?', (proof['work_id'],)).fetchone()
        ticket = c.execute('SELECT * FROM work_tickets WHERE id=?', (proof['ticket_id'],)).fetchone()
        if (not work or work['state'] != 'OPEN' or work['owner'] is not None or work['lease'] is not None
            or not ticket or ticket['work_id'] != work['id'] or ticket['consumed_turn'] != tid
            or ticket['recipient'] != worker or ticket['state'] != 'FAILED'):
            raise RuntimeError('JOURNAL_FAILURE_EXACT_OPEN_SCOPE_REQUIRED')
        if c.execute("SELECT 1 FROM work WHERE owner=? AND state='CLAIMED'", (worker,)).fetchone():
            raise RuntimeError('JOURNAL_FAILURE_UNEXPECTED_HELD_SCOPE')
        operations = [dict(r) for r in c.execute('SELECT * FROM journal WHERE turn_id=? ORDER BY rowid', (tid,))]
        payload = dict(attempt=tid, worker=worker, arm=b.meta(c,'arm'), failure_kind='verified_journal_admission_failure',
            native_turn_id=proof['native_turn_id'], native_thread_id=proof['native_thread_id'], prior_native_turn_ids=proof['prior_native_turn_ids'],
            transport=proof, evidence_files=evidence_files, workspace_rows=workspace_rows,
            journal_sha256=digest(operations), journal_calls=len(operations), held_work=[], work_ids=[work['id']], created_unix=time.time())
        incident = digest(payload)
        c.execute('INSERT INTO technical_incidents VALUES(?,?,?,?,?)', (tid,worker,'SESSION_FAILED',json.dumps(payload),incident))
        c.execute("UPDATE work SET state='TECHNICAL_FAILED' WHERE id=?", (work['id'],))
        c.execute("UPDATE work_tickets SET state='CANCELLED',closure='failed_original_scope' WHERE work_id=? AND state='PENDING'", (work['id'],))
        b.event(c,'TECHNICAL_SESSION_FAILED',dict(turn_id=tid,worker=worker,incident_sha256=incident,effective_increment=0,reason=JOURNAL_REASON,replay_allowed=False))
    record.update(failure_kind='verified_journal_admission_failure', technical_disposition='SESSION_FAILED',
        technical_incident_sha256=incident, operator_replay=False, continuation_settlement=True)
    return incident
