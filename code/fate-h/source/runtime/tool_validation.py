"""Validate model-controlled values before any tool SQL or side effect.

This module only checks input structure. Ownership, versions, source-first
ordering, quotas and mathematical validity remain with their existing owners.
Invalid input is never rewritten or resolved to a guessed identifier.
"""
import json
import math


class InputError(ValueError):
    pass


def fail(path, expected):
    raise InputError('INVALID_TOOL_INPUT ' + path + ': expected ' + expected)


def text(value, path):
    if type(value) is not str or not value.strip():
        fail(path, 'a nonempty string')


def string(value, path):
    if type(value) is not str:
        fail(path, 'a string')


def integer(low=1, high=2**63-1):
    def validate(value, path):
        if type(value) is not int or not low <= value <= high:
            fail(path, 'an integer in [%d, %d], not a boolean' % (low, high))
    return validate


def choice(*values):
    def validate(value, path):
        text(value, path)
        if value not in values:
            fail(path, 'one of ' + ', '.join(values))
    return validate


def optional(check):
    def validate(value, path):
        if value is not None:
            check(value, path)
    return validate


def array(check, low=0, high=None):
    def validate(value, path):
        if type(value) is not list or len(value) < low or (high is not None and len(value) > high):
            fail(path, 'a list of length %s..%s' % (low, high if high is not None else 'bounded by request size'))
        for i, item in enumerate(value):
            check(item, '%s[%d]' % (path, i))
    return validate


def obj(required, extra=None, *, annotations=False):
    def validate(value, path):
        if type(value) is not dict:
            fail(path, 'an object')
        fields = dict(required, **(extra or {}))
        missing = set(required) - set(value)
        unknown = set() if annotations else set(value) - set(fields)
        if missing or unknown:
            raise InputError('INVALID_TOOL_INPUT %s: missing=%s unknown=%s' %
                             (path, sorted(missing), sorted(unknown)))
        for key, item in value.items():
            if key in fields:
                fields[key](item, path + '.' + key)
    return validate


def evidence_id(value, path):
    text(value, path)
    if value.startswith('L-'):
        raise InputError('LEAN_CHECK_ID_IS_NOT_EVIDENCE ' + path +
                         ': use the E-* evidence_id returned with the check; '
                         'put L-* in data.check_id or submit_proof.check_id. '
                         'Exact D-* inputs must also be read and cited with their version. '
                         'No ID is automatically substituted.')


def check_id(value, path):
    text(value, path)
    if value.startswith(('E-', 'D-')):
        raise InputError('LEAN_CHECK_ID_REQUIRED ' + path +
                         ': use the L-* check_id from check_lean; E-* identifies evidence '
                         'and D-* identifies a published delivery. No ID is substituted.')


def replacement_id(value, path):
    if type(value) is not str or not value.strip():
        raise InputError('REPLACEMENT_WORK_ID_REQUIRED ' + path +
                         ': first use propose to create replacement work, then pass its '
                         'returned work_id string to supersede_work. A work description '
                         'object does not create a replacement.')


def standalone(value, path):
    if value is not True:
        fail(path, 'true for an independently reusable result')


EXACT_INPUT = obj({'id': text, 'version': integer()})
PUBLISHED_INPUT = obj({'id': text, 'version': integer(), 'use': text})
SUMMARY_USE = obj({'status': choice('used', 'considered_not_used', 'single_option', 'unavailable'),
                   'reason': text}, {'version': optional(text)})
SPEC = obj({'work_id': text, 'inputs': array(EXACT_INPUT), 'reason': text,
            'partner_basis': text, 'expected_output': text, 'summary_use': SUMMARY_USE})
OFFER = obj({'recipient': optional(integer(1, 32)), 'reason': text,
             'partner_basis': text, 'summary_use': SUMMARY_USE})
CHECK = obj({'issue_id': text, 'status': choice('resolved', 'unresolved', 'contradicted'),
             'tested_predicate': text, 'check_performed': text, 'finding': text,
             'evidence_ids': array(evidence_id, 1)})
RESULT_DATA = {
    'retrieve': obj({'declarations': array(lambda v, p: None, 1), 'applicability': text}, annotations=True),
    'derive': obj({'claim': text, 'proof_plan': text, 'remaining_goals': array(lambda v, p: None)},
                 {'check_id': check_id}, annotations=True),
    'integrate': obj({'claim': text, 'proof_plan': text, 'remaining_goals': array(lambda v, p: None),
                      'check_id': check_id}, annotations=True),
    'repair': obj({'target': text, 'diagnosis': text, 'change': text}, {'check_id': check_id}, annotations=True),
    'review': obj({'target': text, 'version': integer(), 'checks': array(lambda v, p: None, 1),
                   'findings': text, 'verdict': choice('PASS', 'FAIL', 'UNRESOLVED')},
                  {'confidence_check_sha256': text}, annotations=True),
}


def result(value, path):
    obj({'type': choice(*RESULT_DATA), 'standalone': standalone,
         'evidence': array(evidence_id, 1), 'data': lambda v, p: None})(value, path)
    RESULT_DATA[value['type']](value['data'], path + '.data')


# Optional fields with legacy defaults retain those defaults; required semantic
# scope fields in live ticket dispatch are still enforced by invitations.py.
ACTIONS = {
    'gather_context': ({}, {}), 'read_core': ({}, {}),
    'read_task': ({'task': text}, {}),
    'list_work': ({}, {'task': optional(text), 'before_rowid': integer()}),
    'list_deliveries': ({}, {'task': optional(text), 'worker': optional(integer(1, 32)), 'before_rowid': integer()}),
    'read_ticket': ({'ticket_id': text}, {}),
    'decline_ticket': ({'ticket_id': text, 'reason': text}, {}),
    'propose': ({'task': text, 'description': text, 'acceptance': text},
                {'scope_key': text, 'expected_output': text, 'interfaces': text,
                 'main_function': choice('retrieve','derive','integrate','verify'),
                 'inputs': array(EXACT_INPUT), 'review_target': optional(text),
                 'parent_work': optional(text), 'offer': optional(OFFER),
                 'recipient': optional(integer(1, 32)), 'basis': array(text), 'novelty': text}),
    'claim': ({'work_id': text, 'reason': text}, {}),
    'release_claim': ({'work_id': text, 'lease': text, 'reason': text}, {}),
    'reopen': ({'work_id': text, 'reason': text, 'new_evidence': text}, {}),
    'supersede_work': ({'work_id': text, 'replacement_work': replacement_id, 'reason': text}, {}),
    'read_delivery': ({'id': text}, {}), 'read_check': ({'check_id': check_id}, {}),
    'review_precommit': ({'work_id': text, 'lease': text, 'theorem_contract': text,
                          'check_plan': text, 'source_evidence': array(evidence_id, 1)},
                         {'confidence': choice('low', 'medium', 'high'),
                          'scope_constraints': array(text, 1, 4),
                          'verification_questions': array(text, 1, 3),
                          'source_receipts': array(evidence_id, 1)}),
    'read_review_precommit': ({'work_id': text, 'lease': text}, {}),
    'read_pro_review': ({'work_id': text, 'lease': text}, {}),
    'record_review_checks': ({'work_id': text, 'lease': text, 'plan_sha256': text,
                              'checks': array(CHECK, 1, 7)}, {}),
    'publish': ({'work_id': text, 'lease': text, 'results': array(result, 1, 4)},
                {'inputs': array(PUBLISHED_INPUT), 'submit_proof': optional(obj({'check_id': check_id})),
                 'main_function':choice('retrieve','derive','integrate','verify'),'function_change_reason':text}),
    'coordinate': ({'continuation': optional(SPEC),
                    'invitations': array(obj({'recipient': optional(integer(1, 32)), 'spec': SPEC}), 0, 3)}, {}),
    'board_read': ({}, {'task': optional(text)}),
    'board_grep': ({'query': text}, {'task': optional(text), 'after_id': integer(0)}),
    'board_unfold': ({'id': integer()}, {}),
    'board_write': ({'task': text, 'kind': text, 'text': text}, {'detail': string}),
    'message': ({'text': text}, {'recipient': optional(integer(1, 32))}),
}


def comparison(value, path):
    if type(value) is not dict:
        fail(path, 'an A or B comparison object')
    kind = value.get('kind')
    choice('A', 'B')(kind, path + '.kind')
    fields = {'kind': choice(kind), 'worker': integer(1, 32)}
    fields.update({'peer': integer(1, 32)} if kind == 'A' else
                  {'function': choice('retrieve', 'derive', 'integrate', 'verify')})
    obj(fields)(value, path)


def validate(tool, payload):
    text(tool, 'tool')
    if tool == 'shared_board':
        if type(payload) is not dict:
            fail('request', 'an object')
        action = payload.get('action')
        text(action, 'request.action')
        if action not in ACTIONS:
            fail('request.action', 'a documented shared_board action')
        required, extra = ACTIONS[action]
        obj(dict(required, action=choice(action)), extra)(payload, 'request')
    elif tool == 'search_mathlib':
        obj({'task': text, 'query': text})(payload, 'request')
    elif tool == 'check_lean':
        # The checker owns candidate syntax validation and charges its existing
        # Lean quota, including INVALID_INPUT receipts. No candidate is executed
        # before make_source validates every helper/proof field.
        obj({'task': text, 'work_id': text, 'lease': text,
             'candidate': lambda v, p: None})(payload, 'request')
    elif tool == 'local_compute':
        obj({'comparisons': array(comparison, 1, 4096)})(payload, 'request')
    else:
        fail('tool', 'shared_board, search_mathlib, check_lean or local_compute')


def parse(raw):
    def pairs(values):
        d = {}
        for key, value in values:
            if key in d:
                raise InputError('DUPLICATE_JSON_KEY: ' + key)
            d[key] = value
        return d
    def constant(value):
        raise InputError('NONFINITE_JSON_NUMBER: ' + value)
    try:
        value = json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    except RecursionError:
        raise InputError('TOOL_JSON_NESTING_LIMIT') from None
    def finite(item, depth=0):
        if depth > 64:
            raise InputError('TOOL_JSON_NESTING_LIMIT')
        if isinstance(item, float) and not math.isfinite(item):
            raise InputError('NONFINITE_JSON_NUMBER')
        if isinstance(item, (dict, list)):
            for child in item.values() if isinstance(item, dict) else item:
                finite(child, depth + 1)
    finite(value)
    return value
