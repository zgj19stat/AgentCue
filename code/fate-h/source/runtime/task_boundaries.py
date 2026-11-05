"""Public, conservative readiness and exact-obligation reuse for task boundaries.

No semantic equivalence guess, new compiler call or private/uncommitted input.
Only pending, unbound host repair offers can be retired by this module.
"""
import json
from functools import lru_cache
from pathlib import Path
from common import digest


def public_artifacts(c, task):
    return [dict(r, payload=json.loads(r['payload'])) for r in c.execute(
        "SELECT d.* FROM deliveries d JOIN turns t ON t.id=json_extract(d.payload,'$.turn_id') "
        "WHERE d.task=? AND t.state IN ('COMMITTED','INVALID') ORDER BY d.rowid", (task,))]


def checks(c, artifact):
    payload = artifact['payload']
    ids = {x['check_id'] for x in payload.get('attached_checks', [])}
    ids.update(x['data']['check_id'] for x in payload['results'] if x['data'].get('check_id'))
    for cid in sorted(ids):
        row = c.execute('SELECT * FROM lean_checks WHERE id=?', (cid,)).fetchone()
        if row:
            yield dict(row, receipt=json.loads(row['receipt']))


def ready_component(c, artifact):
    """Necessary readiness evidence, not a guarantee of target applicability."""
    if any(x['type']=='retrieve' and x['data'].get('declarations')
           and x['data'].get('applicability') for x in artifact['payload']['results']):
        return True
    return any(x['receipt'].get('valid') and x['receipt'].get('complete')
               and x['receipt'].get('status')=='VERIFIED'
               and not x['receipt'].get('system_error') for x in checks(c, artifact))


@lru_cache(maxsize=10000)
def _obligation(root, relative_dir, request_hash, statement_hash, environment_json):
    directory = (Path(root)/relative_dir).resolve()
    if (Path(root)/'checks').resolve() not in directory.parents:
        raise RuntimeError('CHECK_PATH_ESCAPES_BOARD')
    candidate = json.loads((directory/'candidate.json').read_text())
    environment = json.loads(environment_json)
    if digest({'task':statement_hash,'candidate':candidate,'environment':environment}) != request_hash:
        raise RuntimeError('PUBLIC_COMPONENT_CANDIDATE_CHANGED')
    if candidate.get('mode','target') != 'lemma' or not isinstance(candidate.get('lemma_type'),str):
        return None
    # Preserve internal whitespace, names and helper bodies. This detects exact
    # repeated obligations conservatively, not alpha-/definition-equivalence.
    return digest({'task_statement':statement_hash,'environment':environment,
                   'lemma_type':candidate['lemma_type'].replace('\r\n','\n').strip(),
                   'helpers':candidate.get('helpers',[])})


def obligation(b, check):
    r=check['receipt']
    if r.get('mode')!='lemma' or r.get('status')=='INVALID_INPUT' or r.get('system_error'):
        return None
    return _obligation(str(b.root),check['relative_dir'],r['request_sha256'],
                       r['statement_sha256'],json.dumps(r['environment'],sort_keys=True))


def repaired_by(b,c,artifact):
    """All explicit failing local checks must have exact public verified replacements.

    A review FAIL may concern more than a compiler error, so it is never retired
    by this shortcut. Return replacement IDs for an inspectable retirement event.
    """
    if any(x['type']=='review' and x['data'].get('verdict')=='FAIL'
           for x in artifact['payload']['results']):return []
    failed=[x for x in checks(c,artifact) if not x['receipt'].get('system_error')
            and not (x['receipt'].get('valid') and x['receipt'].get('complete'))]
    keys=[obligation(b,x) for x in failed]
    if not keys or any(x is None for x in keys):return []
    resolved={}
    for other in public_artifacts(c,artifact['task']):
        if other['id']==artifact['id']:continue
        for ck in checks(c,other):
            r=ck['receipt']
            if r.get('valid') and r.get('complete') and r.get('status')=='VERIFIED' and not r.get('system_error'):
                key=obligation(b,ck)
                if key in keys:resolved[key]=other['id']
    return sorted(set(resolved.values())) if all(k in resolved for k in keys) else []


def obsolete_repair(b,c,spec):
    kind=spec.get('inventory_kind','')
    if not kind.startswith('repair-'):return []
    did=kind[len('repair-'):]
    row=c.execute('SELECT * FROM deliveries WHERE id=?',(did,)).fetchone()
    return repaired_by(b,c,dict(row,payload=json.loads(row['payload']))) if row else []
