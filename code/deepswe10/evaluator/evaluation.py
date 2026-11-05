"""Preserve official scores; no alternative grading or worker feedback."""
import hashlib
import json
from pathlib import Path


def official_result(directory, submitted=True):
    if not submitted: return dict(state='unsubmitted',binary_reward=0,official=None)
    directory=Path(directory)
    try:
        v=json.loads((directory/'reward.json').read_text())
        if type(v.get('reward')) not in (int,float) or v['reward'] not in (0,1): raise ValueError('Invalid binary reward')
        # Official prepare --apply-failed writes reward then exits before CTRF.
        if v.get('apply_failed'):
            if v['reward']!=0: raise ValueError('Contradictory apply_failed reward')
            return dict(state='apply_failed',binary_reward=0,official=v,
                missing_optional_files=[f for f in ('ctrf.json','test-stdout.txt','run.log') if not (directory/f).exists()])
        # Require normal canonical evaluator artifacts; stdout is not a score.
        for f in ('ctrf.json','test-stdout.txt','run.log'):
            if not (directory/f).exists(): raise ValueError('Missing '+f)
        json.loads((directory/'ctrf.json').read_text())
    except (OSError,ValueError) as exc:
        return dict(state='infra_error',binary_reward=None,reason=str(exc),official=None)
    return dict(state='apply_failed' if v.get('apply_failed') else 'scored',binary_reward=int(v['reward']),official=v)


def evaluation_key(task, patch_hash, runtime):
    value=dict(task_id=task['task_id'],patch_hash=patch_hash,base=task['base_commit'],
        benchmark_sha=runtime['benchmark_git_sha'],files=task['file_sha256'],
        image_digest=task['resolved_image_digest'],platform=task['resolved_platform'],
        verifier=task['verifier'],runner=runtime['runner_identity'])
    for field in ('replay_identity','baseline_identity'):
        if field in runtime:value[field]=runtime[field]
    if not value['image_digest'] or not value['platform']: raise ValueError('Unresolved runtime identity')
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
