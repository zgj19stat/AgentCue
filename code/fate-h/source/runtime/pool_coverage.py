"""Public coverage facts and LongBench-style baseline/closure pressure.

No hidden answers, latent fits, fabricated certificates, or denominator changes.
Publication coverage is a mechanically observable proxy, not a quality judgment.
"""
import json
from collections import Counter


def inspect(b, c):
    tasks=b.meta(c,'tasks');order={t:i for i,t in enumerate(tasks)}
    artifacts=list(c.execute("SELECT d.task,d.payload FROM deliveries d JOIN turns t ON t.id=json_extract(d.payload,'$.turn_id') WHERE t.state IN ('COMMITTED','INVALID')"))
    published=Counter(r['task'] for r in artifacts)
    # Actual compiler execution; malformed inputs and infrastructure failures
    # do not count as target-check coverage, even if a tool call was recorded.
    # Workers see only checks explicitly attached to public terminal artifacts.
    # Unshared private compiler attempts cannot affect public supply/priority.
    public_checks={x['check_id'] for d in artifacts for x in json.loads(d['payload']).get('attached_checks',[])}
    checked=set()
    for row in c.execute('SELECT id,task,receipt FROM lean_checks'):
        if row['id'] not in public_checks:continue
        receipt=json.loads(row['receipt'])
        if receipt.get('mode')=='target' and receipt.get('status')!='INVALID_INPUT' and not receipt.get('system_error'):
            checked.add(row['task'])
    solved={r[0] for r in c.execute('SELECT task FROM solved')}
    held=Counter(r[0] for r in c.execute("SELECT task FROM work WHERE state='CLAIMED'"))
    budget=b.meta(c,'session_budget',{})
    valid=c.execute("SELECT COUNT(*) FROM turns WHERE state='COMMITTED'").fetchone()[0]
    target=budget.get('target_valid_sessions',64 if b.meta(c,'arm')=='common' else 256)
    remaining=max(0,target-valid)
    missing=[t for t in tasks if t not in published and t not in solved]
    closure=[t for t in tasks if t in published and t not in checked and t not in solved]
    # A planning heuristic, not a promised number of sessions or solvable tasks.
    needed=2*len(missing)+len(closure)
    return {'fixed_denominator':len(tasks),'valid_completed':valid,'remaining_valid_completions':remaining,
        'publication_counts':dict(published),'active_or_held_work_counts':dict(held),
        'published_tasks':len(published),'executed_target_check_tasks':len(checked),'online_certified_tasks':len(solved),
        'target_check_scope':'Executed checks attached to public terminal artifacts; final operator scoring also reports unshared attempts separately',
        'without_publication':missing,'with_publication_without_target_check':closure,
        'uncovered_unstaffed':[t for t in missing if not held[t]],
        'target_checked_unsolved':[t for t in tasks if t in checked and t not in solved],
        'coverage_pressure':remaining<=needed+16,
        'planning_need_heuristic':needed,'pressure_margin':16,
        'pressure_meaning':'Prioritize first substantive passes and genuine closure inputs; this is not a lower bound on proof cost or an output quota.',
        'publication_quality':'Counted public results require later semantic audit; a claim, search call, or proposed work alone is not coverage.',
        'task_order':order}


def priority(info, task):
    """Spread first passes before revisiting deeper work; avoid duplicate staffing."""
    if task in info['uncovered_unstaffed']:level=0
    elif task in info['with_publication_without_target_check']:level=1
    elif task in info['without_publication']:level=2
    else:level=3
    return (level,info['publication_counts'].get(task,0),info['active_or_held_work_counts'].get(task,0))


def packet(b,c):
    info=inspect(b,c)
    return {k:v for k,v in info.items() if k!='task_order'}
