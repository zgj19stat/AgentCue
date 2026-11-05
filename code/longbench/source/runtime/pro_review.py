"""Pro-only, source-backed confidence checks. No ground truth or semantic judge.

The gate verifies disclosure, coverage, source access and literal quotations.
It cannot certify that a worker's claimed resolution is logically correct.
"""
import hashlib
import json

VERSION = 'pro_confidence_review_v1'


def enabled(board, c):
    return board.meta(c, 'pro_confidence_review', False) is True


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def text(value):
    return isinstance(value, str) and bool(value.strip())


def validate_precommit(judgment):
    if judgment.get('confidence') not in ('low', 'medium', 'high'):
        raise ValueError('PRO_REVIEW_CONFIDENCE: lock your own low/medium/high confidence before target reading')
    for key, maximum in [('scope_constraints', 4), ('verification_questions', 3)]:
        values = judgment.get(key)
        if not isinstance(values, list) or not 1 <= len(values) <= maximum or not all(text(v) for v in values) or len(set(values)) != len(values):
            raise ValueError('PRO_REVIEW_PRECOMMIT: require 1..%d distinct concrete %s' % (maximum, key))


def expose_plan(board, c, target):
    """Called only by an actual read_artifact, after the existing precommit guard."""
    start = board.active_source_review(c)
    if not start or (target['id'], target['version']) != (start['target_attempt'], start['target_version']):
        return None
    commit = board.review_view(c, 'review_precommit', start['attempt_id'])
    if not commit:
        raise ValueError('PRO_REVIEW_PRECOMMIT_REQUIRED')
    old = board.review_view(c, 'pro_review_plan', start['attempt_id'])
    if old:
        return old
    art = json.loads(target['artifact'])
    assessment = art.get('answer_assessment') or {}
    judgment = commit['judgment']
    issues = []
    def add(key, question):
        issues.append({'id': key, 'question': question})
    for i, constraint in enumerate(judgment['scope_constraints']):
        add('scope:%d' % i, constraint)
    for i, question in enumerate(judgment['verification_questions']):
        add('reviewer:%d' % i, question)
    if assessment.get('confidence') not in ('medium', 'high'):
        add('author_confidence', 'Check the evidence gap behind the author low or missing confidence; disclosure itself is not resolution.')
    for anomaly in sorted(set(assessment.get('material_anomalies', []))):
        add('anomaly:' + anomaly, 'Resolve this answer-relevant material anomaly: ' + anomaly)
    if assessment.get('tie_break', 'not_needed') != 'not_needed':
        add('tie_break', 'Find source-grounded evidence distinguishing the selected option from its strongest alternative; option order is not evidence.')
    if judgment['choice'] != art.get('final_choice'):
        add('disagreement', 'Identify a checkable error or gap in the locked preliminary judgment and why the target answers the original question better.')
    value = {'protocol': VERSION, 'attempt_id': start['attempt_id'],
             'question': start['question'], 'target_attempt': target['id'],
             'target_version': target['version'], 'precommit_sha256': commit['sha256'],
             'reviewer_confidence': judgment['confidence'],
             'author_assessment': assessment, 'target_choice': art.get('final_choice'),
             'issues': issues,
             'source_read_boundary': c.execute('SELECT COALESCE(MAX(rowid),0) FROM reads').fetchone()[0]}
    value['sha256'] = digest(value)
    board.save_review_view(c, 'pro_review_plan', value)
    return value


def check_quotes(board, c, plan, quotes):
    from board import literal_quote
    if not isinstance(quotes, list):
        raise ValueError('PRO_REVIEW_QUOTES: source_quotes must be a list')
    chunks = {x['id'] for x in board.corpora['MultiDoc']['chunks'] if x['question'] == plan['question']}
    for q in quotes:
        if not isinstance(q, dict) or q.get('project') != 'MultiDoc' or q.get('chunk') not in chunks or not text(q.get('quote')):
            raise ValueError('PRO_REVIEW_QUOTES: cite this question original source')
        if not c.execute("SELECT 1 FROM reads WHERE call_id=? AND kind='source' AND target=? AND rowid>?",
                         (board.call, 'MultiDoc|' + q['chunk'], plan['source_read_boundary'])).fetchone():
            raise ValueError('PRO_REVIEW_FRESH_CHECK: read_source after target disclosure; a search, peer quote, or old read is insufficient')
        if literal_quote(q['quote']) not in literal_quote(board.source_text(q['chunk'])):
            raise ValueError('PRO_REVIEW_QUOTES: quotation is not literal')


def record_checks(board, c, p):
    if not enabled(board, c):
        raise ValueError('PRO_REVIEW_DISABLED')
    start = board.active_source_review(c)
    if not start or start['attempt_id'] != p.get('attempt_id'):
        raise ValueError('PRO_REVIEW_ACTIVE_ATTEMPT_REQUIRED')
    plan = board.review_view(c, 'pro_review_plan', start['attempt_id'])
    if not plan or p.get('plan_sha256') != plan['sha256']:
        raise ValueError('PRO_REVIEW_PLAN: read the exact target and bind its returned plan_sha256')
    current = c.execute('SELECT * FROM finals WHERE question=?', (plan['question'],)).fetchone()
    if not current or (current['attempt_id'], current['version']) != (plan['target_attempt'], plan['target_version']):
        raise ValueError('PRO_REVIEW_STALE_TARGET')
    checks = p.get('checks')
    if not isinstance(checks, list) or not all(isinstance(v, dict) for v in checks):
        raise ValueError('PRO_REVIEW_CHECKS_REQUIRED')
    ids = [v.get('issue_id') for v in checks]
    if not all(isinstance(i, str) for i in ids) or len(ids) != len(set(ids)) or set(ids) != {v['id'] for v in plan['issues']}:
        raise ValueError('PRO_REVIEW_COVERAGE: report every issued check exactly once')
    old = board.review_view(c, 'pro_review_check_receipt', start['attempt_id'])
    if old:
        if old['checks'] == checks:
            return dict(old, idempotent=True)
        raise ValueError('PRO_REVIEW_CHECKS_IMMUTABLE: finish UNRESOLVED or abandon; do not rewrite the receipt')
    pre = board.review_view(c, 'review_precommit', start['attempt_id'])['judgment']
    for v in checks:
        if v.get('status') not in ('resolved', 'unresolved', 'contradicted') or not all(text(v.get(k)) for k in ('tested_predicate', 'check_performed', 'finding', 'answer_implication')):
            raise ValueError('PRO_REVIEW_CHECK: status and concrete predicate/action/finding/answer implication required')
        quotes = v.get('source_quotes', [])
        check_quotes(board, c, plan, quotes)
        if v['status'] == 'resolved':
            if not quotes:
                raise ValueError('PRO_REVIEW_RESOLUTION_REQUIRES_SOURCE')
            if v.get('resolution_basis') not in ('source_comparison', 'source_contradiction', 'scope_mapping_correction', 'calculation_correction'):
                raise ValueError('PRO_REVIEW_EVIDENCE_BASIS: disclosure, confidence, affinity, majority and option order cannot resolve an issue')
            if not text(v.get('alternative_ruled_out')):
                raise ValueError('PRO_REVIEW_ALTERNATIVE_REQUIRED')
            if v['issue_id'] == 'disagreement':
                if v['resolution_basis'] == 'source_comparison' or not text(v.get('precommit_error')):
                    raise ValueError('PRO_REVIEW_REVISION: name a checkable error/gap in the precommit, not a plausible alternative')
                if pre['confidence'] == 'high':
                    anchors = {q['chunk'] for q in pre['source_quotes']}
                    if not anchors.intersection(q['chunk'] for q in quotes):
                        raise ValueError('PRO_REVIEW_HIGH_CONFIDENCE_ANCHOR: recheck and cite an original precommit source before reversing it')
            if v['resolution_basis'] == 'calculation_correction' and not text(v.get('calculation')):
                raise ValueError('PRO_REVIEW_CALCULATION_REQUIRED')
    value = {'protocol': VERSION, 'attempt_id': start['attempt_id'], 'plan_sha256': plan['sha256'],
             'precommit_sha256': plan['precommit_sha256'], 'target_attempt': plan['target_attempt'],
             'target_version': plan['target_version'], 'checks': checks,
             'all_resolved': all(v['status'] == 'resolved' for v in checks),
             'semantic_resolution_verified': False}
    value['sha256'] = digest(value)
    board.save_review_view(c, 'pro_review_check_receipt', value)
    board.event(c, 'PRO_REVIEW_CHECKS_RECORDED', value)
    return value


def validate_finish(board, c, own, commit, detail):
    receipt = board.review_view(c, 'pro_review_check_receipt', own['id']) if own else None
    if not receipt or detail.get('confidence_check_sha256') != receipt['sha256']:
        raise ValueError('PRO_REVIEW_RECEIPT: record_review_checks and bind confidence_check_sha256 before finishing')
    if (receipt['precommit_sha256'], receipt['target_attempt'], receipt['target_version']) != (commit['sha256'], detail['target'], detail['version']):
        raise ValueError('PRO_REVIEW_RECEIPT_BINDING')
    if detail.get('verdict') == 'PASS' and not receipt['all_resolved']:
        raise ValueError('PRO_REVIEW_UNRESOLVED_NO_PASS: unresolved or contradicted checks require UNRESOLVED or FAIL')
    # Persist the verified operational record with the review; never label it semantic truth.
    detail['confidence_check_audit'] = receipt
