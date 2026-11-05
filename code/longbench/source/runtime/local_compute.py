"""Arithmetic over supplied/own immutable cached parameters; no fresh state or network."""
import hashlib
import json
import math
import os
import re
import sys
import time
from pathlib import Path

KEYS = ('version', 'dimension', 'worker_ids', 'type_keys', 'alpha', 'beta', 'gamma', 'Z', 'W')
TYPES = ['MultiDoc/extract', 'MultiDoc/compare', 'MultiDoc/inference', 'MultiDoc/review']


def parameter_payload(summary):
    if not isinstance(summary, dict) or any(k not in summary for k in KEYS):
        raise ValueError('Supply the complete cached parameter packet')
    p = {k: summary[k] for k in KEYS}
    if not isinstance(p['version'], str) or not p['version'].startswith('joint-c'):
        raise ValueError('Named checkpoint version required')
    if type(p['dimension']) is not int or p['dimension'] != 2 or p['worker_ids'] != list(range(1, 33)) or p['type_keys'] != TYPES:
        raise ValueError('Expected all 32 workers and four functions in the fixed two-dimensional model')
    for key, rows, width in [('alpha', 32, None), ('beta', 32, None), ('gamma', 4, None), ('Z', 32, 2), ('W', 4, 2)]:
        value = p[key]
        if not isinstance(value, list) or len(value) != rows:
            raise ValueError('Wrong parameter shape: ' + key)
        if width is not None and any(not isinstance(row, list) or len(row) != width for row in value):
            raise ValueError('Wrong latent shape: ' + key)
        numbers = [x for row in value for x in row] if width is not None else value
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in numbers):
            raise ValueError('Finite numerical parameters required')
    return p


def parameter_digest(summary):
    return hashlib.sha256(json.dumps(parameter_payload(summary), sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def validate_request(request):
    if isinstance(request, dict) and set(request) == {'cache', 'comparisons'}:
        cache = request['cache']
        if not isinstance(cache, dict) or set(cache) != {'version', 'parameter_sha256'} or not re.fullmatch(r'joint-c(?:32|64|96|128|160|192|224|256)', str(cache['version'])) or not re.fullmatch(r'[0-9a-f]{64}', str(cache['parameter_sha256'])):
            raise ValueError('Use the exact immutable-cache token returned by the complete summary read')
        # Validate identities without loading any file in the command validator.
        dummy = {'version': cache['version'], 'dimension': 2, 'worker_ids': list(range(1, 33)),
                 'type_keys': TYPES, 'alpha': [0]*32, 'beta': [0]*32, 'gamma': [0]*4,
                 'Z': [[0, 0] for _ in range(32)], 'W': [[0, 0] for _ in range(4)]}
        validate_request({'summary': dummy, 'comparisons': request['comparisons']})
        return None, request['comparisons']
    if not isinstance(request, dict) or set(request) != {'summary', 'comparisons'}:
        raise ValueError('Only summary and comparisons are accepted; no paths, code or state reads')
    if set(request['summary']) != set(KEYS):
        raise ValueError('Supply only the cached parameter packet, without new state or instructions')
    p = parameter_payload(request['summary'])
    pairs = request['comparisons']
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= 4096:
        raise ValueError('Supply a batch of 1–4096 numerical comparisons')
    for row in pairs:
        if not isinstance(row, dict) or row.get('kind') not in ['A', 'B']:
            raise ValueError('A or B comparison required')
        required = {'kind', 'worker', 'peer'} if row['kind'] == 'A' else {'kind', 'worker', 'function'}
        if set(row) != required or type(row['worker']) is not int or row['worker'] not in p['worker_ids']:
            raise ValueError('Valid worker identity and exact comparison fields required')
        if row['kind'] == 'A' and (type(row['peer']) is not int or row['peer'] not in p['worker_ids'] or row['peer'] == row['worker']):
            raise ValueError('Cooperation excludes self and unknown peers')
        if row['kind'] == 'B' and row['function'] not in TYPES:
            raise ValueError('Use the exact function mapping')
    return p, pairs


def compute(request):
    started = time.perf_counter()
    p, pairs = validate_request(request)
    if p is None:
        raise ValueError('Resolve only the bound session cache before pure arithmetic')
    values = []
    for row in pairs:
        i = p['worker_ids'].index(row['worker'])
        if row['kind'] == 'A':
            j = p['worker_ids'].index(row['peer'])
            product = sum(x*y for x, y in zip(p['Z'][i], p['Z'][j]))
            log_mean = p['alpha'][i] + p['alpha'][j] + product
        else:
            j = p['type_keys'].index(row['function'])
            product = sum(x*y for x, y in zip(p['Z'][i], p['W'][j]))
            log_mean = p['beta'][i] + p['gamma'][j] + product
        mean = math.exp(log_mean)
        if not math.isfinite(mean):
            raise ValueError('Nonfinite fitted mean')
        activity_terms = {'alpha_i':p['alpha'][i],'alpha_j':p['alpha'][j]} if row['kind']=='A' else {'beta_i':p['beta'][i],'gamma_k':p['gamma'][j]}
        values.append(dict(row, inner_product=product, affinity_term=product,
            activity_terms=activity_terms, activity_term=sum(activity_terms.values()),
            log_fitted_mean=log_mean, fitted_mean_count=mean))
    return {'version': p['version'], 'parameter_sha256': parameter_digest(p), 'values': values,
            'comparison_batch_sha256': hashlib.sha256(json.dumps({'parameter_sha256':parameter_digest(p),'comparisons':pairs},sort_keys=True,separators=(',',':')).encode()).hexdigest(),
            'board_actions': 0, 'elapsed_seconds': time.perf_counter()-started,
            'meaning': 'Numerical comparisons only. Expected cumulative counts are not competence, success probabilities, task priority or assignments.'}


def resolve_own_cache(request):
    validate_request(request)
    if 'summary' in request:
        return request
    cid = os.environ.get('EXPERIMENT_CALL_ID', '')
    if not re.fullmatch(r'S[0-9]{5}', cid):
        raise ValueError('Pure cache identity is bound by the actual CLI session')
    # The fixed path contains only this call's previously delivered parameters.
    # No caller-supplied path, other call, board database or live-state read.
    path = Path(__file__).resolve().parent / 'summary_cache' / cid / (request['cache']['version'] + '.json')
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise ValueError('Immutable cache must be a regular snapshot')
    cached = json.loads(path.read_text())
    if cached.get('call_id') != cid or parameter_digest(cached['parameters']) != request['cache']['parameter_sha256']:
        raise ValueError('Immutable cache does not match the actual returned token')
    return {'summary': cached['parameters'], 'comparisons': request['comparisons']}


def act_raw(raw):
    """Reject input before any cache read; allow correction in the same session."""
    try:
        if len(raw) > 1024*1024:
            raise ValueError('Pure calculation request exceeds size limit')
        request = json.loads(raw)
        validate_request(request)
    except Exception as exc:
        return {'ok': False, 'failure_class': 'ordinary',
                'error_code': 'INVALID_LOCAL_REQUEST', 'error': str(exc),
                'request_sha256': hashlib.sha256(raw.encode()).hexdigest(),
                'board_actions': 0,
                'recovery': 'Correct this local input in the same session and budget. '
                            'A compares different workers only: exclude your own worker ID from peers. '
                            'B accepts your own or another documented worker ID with an exact documented function. '
                            'Reuse the complete summary/cache token already returned to this session.'}
    try:
        return {'ok': True, 'result': compute(resolve_own_cache(request))}
    except Exception as exc:
        return {'ok': False, 'failure_class': 'ordinary', 'error_code': 'LOCAL_CALC_ERROR',
                'error': str(exc), 'board_actions': 0,
                'recovery': 'Check the previously returned complete summary/cache token and inputs; '
                            'correct locally within this session. No result was produced.'}


if __name__ == '__main__':
    from tool_journal import Journal
    raw = sys.stdin.read(1024*1024+1)
    journal = Journal('local_compute', raw, Path(__file__).resolve().parent)
    response = act_raw(raw)
    raise SystemExit(journal.emit(response))
