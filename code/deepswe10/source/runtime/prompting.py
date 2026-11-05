import json
from common import ROOT, config


def developer(root=ROOT):return (root/'prompts/Developer.txt').read_text()


def instruction(arm,worker):
    shared=(ROOT/'prompts/Shared_policy.txt').read_text().replace('{{SESSION_TIMEOUT_SECONDS}}',str(config()['cli_timeout_seconds']))
    s=f'Worker identity: {worker}.\n'+shared+'\n'+(ROOT/'prompts/Tool_interface.txt').read_text()
    s+='\n'+(ROOT/'prompts'/({'common':'Common','base':'Base','pro':'Base','history':'History'}[arm]+'.txt')).read_text()
    if arm=='pro':s+='\n'+(ROOT/'prompts/Pro.txt').read_text()
    return s


def turn_message(tid,context,admission='bound_work_ticket'):
    return json.dumps({'work_turn':tid,'admission':admission,'context':context,'instruction':'Execute your bound ticket; only initial exploration selects freely and starts by reading initial_task_hint. Inspect same-task and cross-task public gaps across the ten-task pool early during this productive session, before spending the entire session on a long test. A repair owner covers only its declared write scope; independent component, test and early public-artifact review outputs may proceed. Use availability.live_tickets and is_queued, never a HOST prefix, to decide whether work is already offered. open_without_offer means no worker is scheduled. Read exact public inputs and explicitly offer at most three useful independent scopes with concrete outputs; invitations dispatch only after your session commits. A failed original scope cannot be retried, reoffered, renamed or transferred. Its task remains available for distinct independent work. After publishing, inspect next_work for suitable same-function cross-task work. choose_next_ticket requests an existing offer without cloning it; coordinate continuation requests a new or unoffered scope. Finish with continue only when choosing concrete next work. Otherwise sleep. Refresh the public overview and record exact offered work IDs or evidence-backed dependency/no-useful-independent-gap reasons in work_summary. Never claim host work is queued without a live ticket. No coordination-only wake, invitation quota or artificial busywork. Use handoff_status.release_on_commit to identify real independent peer work waiting for your commit; hand off a useful milestone promptly before starting another unrelated long test, retaining unfinished own work only with a valid concrete continuation. Core News is pinned for this turn.'},ensure_ascii=False)


def validate_final(value):
    if not isinstance(value,dict) or value.get('status') not in ('completed','continue','blocked','no_work'):raise ValueError('Invalid final status')
    if any(not isinstance(value.get(k),str) for k in ('work_summary','method_note','continuation','uncertainty')):raise ValueError('Final evidence and method fields required')
    return value
