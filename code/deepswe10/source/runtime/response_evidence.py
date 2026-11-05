"""Bounded private response evidence; never store signing headers or replay bytes."""
import hashlib
import json
import os
from pathlib import Path
from common import write

LIMIT = 32 * 1024 * 1024
LOCAL_CODES = {'server_error', 'internal_error', 'overloaded_error', 'capacity_exceeded',
               'rate_limit_exceeded', 'rate_limit_error'}
DENIED = ('cyberpolicy', 'policyviolation', 'contentfilter', 'authentication',
          'authorization', 'credential', 'accessdenied', 'invalidsignature')
NETWORK_ERRORS = {'TimeoutError','ConnectionResetError','ConnectionAbortedError',
                  'BrokenPipeError','RemoteDisconnected','IncompleteRead'}


def http_error_metadata(raw):
    """Retain a bounded JSON error for classification, bound to response.bin."""
    if len(raw)>65536:return None
    try:value=json.loads(raw)
    except (ValueError,UnicodeError):return None
    if not isinstance(value,dict) or set(value)!={'error'}:return None
    error=value['error']
    if (not isinstance(error,dict) or set(error)-{'code','type','message','param'}
        or not isinstance(error.get('code'),str)
        or not isinstance(error.get('message'),str)
        or error.get('type') is not None and not isinstance(error['type'],str)):
        return None
    return error


def local_rate_limit(receipt):
    if (receipt.get('schema')!='deepswe-response-evidence-v1'
        or receipt.get('http_status')!=429 or receipt.get('content_type')!='application/json'
        or receipt.get('eof') is not True or receipt.get('connection_closed') is not True
        or receipt.get('error_type') is not None or not receipt.get('response_sha256')
        or type(receipt.get('response_bytes')) is not int or not 0<receipt['response_bytes']<=65536):
        return None
    error=receipt.get('http_error')
    if not isinstance(error,dict):return None
    normalized=''.join(c for c in json.dumps(error).lower() if c.isalnum())
    if any(marker in normalized for marker in DENIED):return None
    if (error.get('code') in ('rate_limit_exceeded','rate_limit_error')
        and error.get('type') in (None,'rate_limit_error')):
        return 'provider_rate_limit_terminal'
    return None


class ResponseObserver:
    def __init__(self):
        self.pending = b''
        self.completed = self.failed = False
        self.usage = None
        self.terminals = []
        self.malformed = False
        self.after_terminal = False

    def feed(self, chunk):
        self.pending += chunk
        if len(self.pending) > LIMIT:
            raise RuntimeError('RESPONSE_EVENT_TOO_LARGE')
        while b'\n' in self.pending:
            line, self.pending = self.pending.split(b'\n', 1)
            line = line.rstrip(b'\r')
            if not line.startswith(b'data:'):
                continue
            data = line[5:].strip()
            if data == b'[DONE]':
                continue
            try:
                event = json.loads(data)
            except ValueError:
                self.malformed = True
                continue
            if not isinstance(event, dict):
                self.malformed = True
                continue
            if self.terminals:
                self.after_terminal = True
            kind = event.get('type')
            if kind in ('response.completed', 'response.failed', 'response.incomplete'):
                response = event.get('response') or {}
                if not isinstance(response, dict):
                    self.malformed = True
                    continue
                # response.bin retains every original byte. Keep only the fields
                # needed for classification in the frequently persisted journal,
                # binding all omitted terminal fields with a canonical hash.
                terminal_hash=hashlib.sha256(json.dumps(response,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
                metadata={k:response[k] for k in ('id','status','model','error','incomplete_details','usage') if k in response}
                self.terminals.append({'type':kind, 'response':metadata,'full_response_sha256':terminal_hash})
                self.completed = True
                self.failed = kind != 'response.completed'
                self.usage = response.get('usage')

    def evidence(self):
        return dict(terminal_count=len(self.terminals),
                    terminal=self.terminals[-1] if self.terminals else None,
                    malformed=self.malformed, after_terminal=self.after_terminal,
                    trailing_bytes=len(self.pending.strip()))


def local_terminal(receipt):
    """A closed, fully saved, explicitly identified failure may be isolated.

    A zero token count or generic TERMINAL label never grants this permission.
    Unknown/partial streams require the separate transport-unknown proof.
    """
    rate_limit=local_rate_limit(receipt)
    if rate_limit:return rate_limit
    if (receipt.get('schema') != 'deepswe-response-evidence-v1'
        or receipt.get('http_status') != 200 or receipt.get('content_type') != 'text/event-stream'
        or receipt.get('eof') is not True or receipt.get('connection_closed') is not True
        or receipt.get('error_type') is not None or not receipt.get('response_sha256')
        or type(receipt.get('response_bytes')) is not int or receipt['response_bytes'] <= 0):
        return None
    observed = receipt.get('observed', {})
    if (observed.get('terminal_count') != 1 or observed.get('malformed') is not False
        or observed.get('after_terminal') is not False or observed.get('trailing_bytes') != 0):
        return None
    event = observed.get('terminal') or {}
    response = event.get('response') or {}
    if not isinstance(response.get('id'), str) or not response['id']:
        return None
    if response.get('model') not in (None, 'openai.gpt-5.6-sol'):
        return None
    error = response.get('error') or {}
    details = response.get('incomplete_details') or {}
    if not isinstance(error, dict) or not isinstance(details, dict):
        return None
    normalized = ''.join(c for c in json.dumps([error, details]).lower() if c.isalnum())
    if any(marker in normalized for marker in DENIED):
        return None
    if event.get('type') == 'response.failed' and response.get('status') == 'failed':
        code = error.get('code') or error.get('type')
        if code in LOCAL_CODES:
            return 'provider_terminal_failure'
    if (event.get('type') == 'response.incomplete' and response.get('status') == 'incomplete'
        and details.get('reason') == 'max_output_tokens'):
        return 'response_output_limit'
    return None


def local_unknown(receipt):
    """Only lost model-response data; never permission to replay that request.

    The controller must additionally prove native termination, settled host tools,
    saved workspaces and exact history. Missing resource usage stays unknown.
    """
    if (receipt.get('schema')!='deepswe-response-evidence-v1'
        or receipt.get('connection_closed') is not True or not receipt.get('response_sha256')
        or type(receipt.get('response_bytes')) is not int or receipt['response_bytes']<0
        or receipt.get('http_status') in (401,403)):
        return False
    observed=receipt.get('observed',{})
    terminal=observed.get('terminal') or {}
    response=terminal.get('response') or {}
    # Explicit policy/identity errors retain their stricter handling.
    normalized=''.join(c for c in json.dumps([response.get('error'),response.get('incomplete_details')]).lower() if c.isalnum())
    if any(marker in normalized for marker in DENIED):return False
    if response.get('model') not in (None,'openai.gpt-5.6-sol'):return False
    if observed.get('malformed') or observed.get('after_terminal') or observed.get('terminal_count',0)>1:
        return False
    if receipt.get('error_type') in NETWORK_ERRORS:return True
    return (receipt.get('eof') is True and receipt.get('http_status')==200
            and receipt.get('content_type')=='text/event-stream'
            and receipt.get('error_type') is None and observed.get('terminal_count')==0)


class ResponseTrace:
    def __init__(self, root, key, attempt, response=None):
        self.directory = Path(root)/'responses'/hashlib.sha256(key.encode()).hexdigest()/str(attempt)
        self.directory.mkdir(parents=True, exist_ok=False)
        self.path = self.directory/'response.bin'
        self.file = self.path.open('xb')
        self.hash = hashlib.sha256()
        self.size = 0
        self.done = False
        self.observer = ResponseObserver()
        self.receipt = dict(schema='deepswe-response-evidence-v1', http_status=None,
            content_type=None,provider_request_id=None,signing_headers_saved=False)
        if response is not None:self.headers(response)

    def headers(self,response):
        self.receipt.update(http_status=response.status,
            content_type=(response.getheader('Content-Type') or '').split(';')[0].strip().lower(),
            provider_request_id=response.getheader('x-amzn-requestid') or response.getheader('x-request-id'),
            signing_headers_saved=False)

    def feed(self, chunk):
        if self.size + len(chunk) > LIMIT:
            raise RuntimeError('RESPONSE_EVIDENCE_LIMIT')
        self.file.write(chunk)
        self.file.flush()
        os.fsync(self.file.fileno())
        self.hash.update(chunk)
        self.size += len(chunk)
        if self.receipt['content_type'] == 'text/event-stream':
            self.observer.feed(chunk)

    def close(self, *, eof, connection_closed, error_type=None):
        if self.done:
            raise RuntimeError('RESPONSE_EVIDENCE_ALREADY_CLOSED')
        self.file.flush()
        os.fsync(self.file.fileno())
        self.file.close()
        self.receipt.update(eof=eof, connection_closed=connection_closed,
            error_type=error_type, response_sha256=self.hash.hexdigest(), response_bytes=self.size,
            observed=self.observer.evidence())
        if self.receipt['http_status']==429 and self.receipt['content_type']=='application/json':
            self.receipt['http_error']=http_error_metadata(self.path.read_bytes()) if self.size<=65536 else None
        write(self.directory/'receipt.json', self.receipt)
        self.done = True
        return self.receipt


def verify_files(directory, receipt):
    directory = Path(directory)
    raw = (directory/'response.bin').read_bytes()
    if (len(raw) != receipt['response_bytes'] or hashlib.sha256(raw).hexdigest() != receipt['response_sha256']
        or json.loads((directory/'receipt.json').read_text()) != receipt):
        raise RuntimeError('RESPONSE_EVIDENCE_CHANGED')
    observer = ResponseObserver()
    if receipt.get('content_type')=='text/event-stream':observer.feed(raw)
    if observer.evidence() != receipt['observed']:
        raise RuntimeError('RESPONSE_TERMINAL_EVIDENCE_MISMATCH')
    if 'http_error' in receipt:
        if (receipt.get('http_status')!=429 or receipt.get('content_type')!='application/json'
            or receipt['http_error']!=http_error_metadata(raw)):
            raise RuntimeError('RESPONSE_HTTP_ERROR_EVIDENCE_MISMATCH')
