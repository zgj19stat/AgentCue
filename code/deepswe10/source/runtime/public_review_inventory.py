"""Public review identities and worker gap checks; no artifact-triggered host wakes.

New protocol v2 keeps one production-candidate first review in controller.py.
Additional reviews require a worker-authored concrete gap, not artifact existence.
"""
import json

from common import digest
from delivery import PATCH_TYPES, review_identity
import recovery

KIND = 'public-artifact-review'


def exact_key(target):
    return 'public-artifact-review-' + digest([target['id'], target['version']])


def patch_identity(b, c, target):
    if not any(r['type'] in PATCH_TYPES for r in target['payload']['results']):
        return None
    identity = review_identity(b, c, target)
    return identity['base_commit'], identity['patch_sha256']


def content_key(b, c, target):
    """A renamed/re-published identical result is not new review demand."""
    patch = patch_identity(b, c, target)
    if patch:
        content = dict(patch_base=patch[0], patch_sha256=patch[1])
    else:
        content = dict(results=sorted((dict(type=r['type'], data=r['data'])
            for r in target['payload']['results'] if r['type'] in ('behavior', 'analysis', 'design')),
            key=lambda r: r['type']), inputs=sorted((dict(id=r['id'], version=r['version'])
            for r in target['payload'].get('inputs', [])), key=lambda r: (r['id'], r['version'])))
    return 'public-artifact-review-content-' + digest([target['task'], content])


def ever_designated(b, c, target):
    """A promoted patch stays in the candidate inventory, including new IDs."""
    patch = patch_identity(b, c, target)
    ids = {r[0] for r in c.execute('SELECT delivery FROM designated WHERE task=?', (target['task'],))}
    ids.update(json.loads(r[0])['delivery'] for r in c.execute(
        "SELECT payload FROM events WHERE kind='CANDIDATE_DESIGNATED' "
        "AND json_extract(payload,'$.task')=?", (target['task'],)))
    if target['id'] in ids:
        return True
    return bool(patch and any(patch_identity(b, c, b.published(c, did)) == patch
                             for did in ids))


def source_ready(b, c, target, *, fail_unknown=False):
    tid = target['payload'].get('turn_id')
    turn = c.execute('SELECT state FROM turns WHERE id=?', (tid,)).fetchone()
    if not turn or turn['state'] != 'COMMITTED':
        return False
    if c.execute("SELECT 1 FROM journal WHERE turn_id=? AND state!='DONE'", (tid,)).fetchone():
        if fail_unknown:
            raise RuntimeError('PUBLIC_ARTIFACT_SOURCE_UNKNOWN_EFFECT_NO_DISPATCH')
        return False
    return not recovery.failed_scope(c, target['work_id'])


def eligible_form(target):
    forms = {r['type'] for r in target['payload']['results']}
    # Mixed review output must not recursively create review-of-review demand.
    return 'review' not in forms and bool(forms & ({'behavior', 'design'} | set(PATCH_TYPES)))


def work_targets_version(c, work, target):
    import invitations as I
    spec = I.work_spec(c, work['id'])
    version = spec.get('review_target_version')
    refs = [r for r in spec.get('inputs', []) if r['id'] == target['id']]
    if version is None and refs:
        version = refs[0]['version']
    # Legacy scopes without a pinned version cannot establish a new opportunity.
    return work['target'] == target['id'] and (version is None or version == target['version'])


def corresponding_review(c, target):
    for row in c.execute('SELECT payload FROM deliveries WHERE task=?', (target['task'],)):
        if any(r['type'] == 'review' and r['data']['target'] == target['id']
               and r['data']['version'] == target['version']
               for r in json.loads(row[0])['results']):
            return True
    return False


def existing_scope(c, target, *, excluding=None):
    # A prior rejected/failed scope is also evidence that this opportunity has
    # already been offered. Do not revive it by changing its description or ID.
    return any(r['id'] != excluding and work_targets_version(c, r, target)
               for r in c.execute('SELECT * FROM work WHERE target=?', (target['id'],)))


def guard_new_scope(b, c, target_id, verification_gap=None, *, issuer_turn=None):
    """Reject duplicate concrete review demand without changing review permissions."""
    import invitations as I
    target = b.published(c, target_id)
    # Non-ticket unit fixtures retain their old concise proposal shape.
    own_pending=(issuer_turn is not None and target['payload'].get('turn_id')==issuer_turn
                 and target['worker']==b.turn(c,issuer_turn)['worker'])
    if b.meta(c, 'ticket_dispatch', False) and not own_pending and not source_ready(b, c, target, fail_unknown=True):
        raise ValueError('WORKER_REVIEW_REQUIRES_SETTLED_PUBLIC_TARGET')
    if not verification_gap:
        return
    gap = ' '.join(verification_gap.casefold().split())
    content = content_key(b, c, target)
    for row in c.execute('SELECT * FROM work WHERE task=? AND target IS NOT NULL', (target['task'],)):
        spec = I.work_spec(c, row['id'])
        if ' '.join((spec.get('verification_gap') or '').casefold().split()) != gap:
            continue
        prior = b.published(c, row['target'])
        if content_key(b, c, prior) == content:
            raise ValueError('VERIFICATION_GAP_OPPORTUNITY_EXISTS: ' + row['id'])


def consumed(c, wid):
    return bool(c.execute("SELECT 1 FROM work_tickets WHERE work_id=? AND "
        "(state IN ('REJECTED','CLOSED_NO_DELIVERY','CLOSED_DELIVERED','FAILED') "
        "OR (state='CANCELLED' AND COALESCE(closure,'')!='replanned'))", (wid,)).fetchone())


def validate_publication(b, c, work, spec, results):
    """The host review cannot be silently satisfied by an unrelated artifact."""
    if spec.get('inventory_kind') != KIND:
        return
    target = b.published(c, work['target'])
    if (target['version'] != spec['review_target_version']
            or review_identity(b, c, target) != spec['review_identity']
            or digest(target['payload']) != spec['source_payload_sha256']
            or target['lineage'] != spec['source_lineage']
            or not source_ready(b, c, target)
            or recovery.failed_scope(c, work['id'])):
        raise ValueError('PUBLIC_ARTIFACT_REVIEW_SOURCE_CHANGED_OR_UNSETTLED')
    reviews = [r for r in results if r.get('type') == 'review']
    if (len(reviews) != 1 or reviews[0]['data'].get('target') != target['id']
            or reviews[0]['data'].get('version') != spec['review_target_version']):
        raise ValueError('PUBLIC_ARTIFACT_REVIEW_EXACT_VERDICT_REQUIRED_OR_DECLINE')


def valid(b, c, work, spec, ticket, worker):
    target = b.published(c, work['target'])
    if (target['version'] != spec['review_target_version']
            or review_identity(b, c, target) != spec['review_identity']
            or digest(target['payload']) != spec['source_payload_sha256']
            or target['lineage'] != spec['source_lineage']
            or not eligible_form(target) or not source_ready(b, c, target)
            or recovery.failed_scope(c, work['id']) or consumed(c, work['id'])):
        return False
    # An already-owned review may finish as a component review after promotion.
    # It must not be reclassified into a candidate review or reassigned.
    retained = (ticket['kind'] == 'continuation' and work['state'] == 'CLAIMED'
                and work['owner'] == worker)
    if ever_designated(b, c, target) and not retained:
        return False
    if corresponding_review(c, target):
        return False
    return True


def retired(b, c, work, spec):
    target = b.published(c, work['target'])
    return (target['version'] != spec['review_target_version']
            or review_identity(b, c, target) != spec['review_identity']
            or digest(target['payload']) != spec['source_payload_sha256']
            or target['lineage'] != spec['source_lineage']
            or ever_designated(b, c, target) or corresponding_review(c, target)
            or consumed(c, work['id']))


def replenish(b, c):
    """Protocol v2: publishing an artifact never creates an automatic review ticket."""
    return None
