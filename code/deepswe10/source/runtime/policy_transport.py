"""Verified provider policy refusals close only their failed scope; never retry it."""
import hashlib
import json
from common import sha
from response_evidence import verify_files

SCHEMA = 'verified-provider-policy-session-v1'


def is_policy(receipt):
    if (receipt.get('schema') != 'deepswe-response-evidence-v1'
        or receipt.get('http_status') != 200 or receipt.get('content_type') != 'text/event-stream'
        or receipt.get('eof') is not True or receipt.get('connection_closed') is not True
        or receipt.get('error_type') is not None or not receipt.get('response_sha256')
        or type(receipt.get('response_bytes')) is not int or receipt['response_bytes'] <= 0):
        return False
    obs=receipt.get('observed',{})
    if (obs.get('terminal_count') != 1 or obs.get('malformed') is not False
        or obs.get('after_terminal') is not False or obs.get('trailing_bytes') != 0):return False
    event=obs.get('terminal') or {};r=event.get('response') or {};error=r.get('error') or {}
    return (event.get('type')=='response.failed' and r.get('status')=='failed'
            and isinstance(r.get('id'),str) and bool(r['id'])
            and r.get('model') in (None,'openai.gpt-5.6-sol')
            and isinstance(error,dict) and error.get('code')=='cyber_policy')


def validate(proof,worker,session):
    if (proof.get('schema')!=SCHEMA or proof.get('worker')!=worker or proof.get('session')!=session
        or proof.get('closed') is not False or proof.get('unknown_effects')!=0
        or proof.get('operator_turn_replays')!=0
        or proof.get('active_request_keys')!=[] or proof.get('waiting_request_keys')!=[]):
        raise RuntimeError('POLICY_TRANSPORT_UNSETTLED')
    failed=[]
    for row in proof.get('requests',[]):
        if row.get('worker')!=worker or row.get('session')!=session:
            raise RuntimeError('POLICY_TRANSPORT_IDENTITY_MISMATCH')
        if row.get('state')=='COMPLETE' and type(row.get('attempts')) is int and row['attempts']>=1:continue
        if (row.get('state')=='TERMINAL' and row.get('attempts')==0
            and row.get('blocked_before_send_reason')=='SESSION_ABORTED_NO_SEND'
            and row.get('http_write_started_monotonic') is None):continue
        if (row.get('state')=='TERMINAL' and type(row.get('attempts')) is int and row['attempts']>=1
            and row.get('http_write_started_monotonic') is not None
            and isinstance(row.get('key'),str) and row['key'].startswith(str(worker)+':'+session+':')
            and is_policy(row.get('response_evidence',{}))):
            failed.append(row);continue
        raise RuntimeError('PROVIDER_POLICY_NOT_VERIFIED')
    if len(failed)!=1:raise RuntimeError('EXACT_PROVIDER_POLICY_TERMINAL_REQUIRED')
    return failed


def evidence_names(proof):
    names={'native_history_failed.json','policy_gate_failure.json'}
    for row in validate(proof,proof['worker'],proof['session']):
        prefix='policy_responses/'+hashlib.sha256(row['key'].encode()).hexdigest()
        names.update(prefix+'/'+n for n in ('response.bin','receipt.json'))
    return names


def verify(directory,record,evidence):
    proof=evidence['proof'];files=evidence['files']
    failed=validate(proof,record['worker'],record['id'])
    if set(files)!=evidence_names(proof):raise RuntimeError('POLICY_EVIDENCE_FILES_REQUIRED')
    for name,digest in files.items():
        if sha(directory/name)!=digest:raise RuntimeError('POLICY_EVIDENCE_FILE_CHANGED')
    if json.loads((directory/'policy_gate_failure.json').read_text())!=proof:
        raise RuntimeError('POLICY_TRANSPORT_FILE_MISMATCH')
    history=json.loads((directory/'native_history_failed.json').read_text());thread=history['thread'];turns=thread['turns']
    if (thread['id']!=record['native_thread_id']
        or [t['id'] for t in turns]!=record['prior_native_turn_ids']+[record['native_turn_id']]
        or turns[-1].get('status') not in ('failed','interrupted')):
        raise RuntimeError('POLICY_NATIVE_HISTORY_NOT_TERMINAL')
    for row in failed:
        verify_files(directory/'policy_responses'/hashlib.sha256(row['key'].encode()).hexdigest(),row['response_evidence'])
