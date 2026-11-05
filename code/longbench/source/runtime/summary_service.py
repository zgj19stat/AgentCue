"""Fixed 32x4 estimator and public view. Fits immutable statistical snapshots; common/final boundaries are drained."""
import time
from pathlib import Path
import numpy as np
from observations import reconstruct
from checkpoint_estimator import fit_counts, FIXED_TYPE_KEYS, FIXED_WORKER_IDS


def fit_snapshot(path, cfg, previous=None, completed=32):
    started = time.time()
    obs = reconstruct(Path(path))
    model = fit_counts(obs['A'], obs['B'], FIXED_WORKER_IDS, FIXED_TYPE_KEYS,
                       completed, previous=previous, max_iter=cfg['pgd_iterations'],
                       gradient_tolerance=cfg['gradient_tolerance'],
                       first_checkpoint=cfg.get('first_summary_checkpoint',32))
    model.update(publishable=True, coverage={'workers': 32, 'types': 4},
                 worker_support=[{'participation_count': int(obs['B'][i].sum()),
                                  'cooperation_count': int(obs['A'][i].sum()),
                                  'type_counts': {op: int(obs['B'][i, j]) for j, op in enumerate(FIXED_TYPE_KEYS)},
                                  'has_delivered_results': bool(obs['B'][i].sum()),
                                  'support_sufficient_for_preference': None,
                                  'interpretation': 'Assess support against actual work; nonzero counts alone do not certify a preference'}
                                 for i in range(32)])
    return {'model': model, 'fit_started_unix': started, 'fit_ended_unix': time.time(),
            'observations': {'A': obs['A'].tolist(), 'B': obs['B'].tolist(),
                             'cutoff_event_id': obs['cutoff_event_id'], 'ledger': obs['ledger']}}


def public_model(fit, completed, info):
    model = fit['model']
    public = {k: model[k] for k in ['kind', 'worker_ids', 'Z', 'W', 'alpha', 'beta', 'gamma', 'dimension', 'worker_support']}
    public.update(type_keys=['MultiDoc/' + op for op in model['type_keys']],
                  version='joint-c%d' % completed, completed_calls=completed, start=0.0,
                  end=info['end'], cutoff_event_id=info['cutoff_event_id'],
                  record_scope='cumulative', retained_previous_estimate=False,
                  current_coverage=model['coverage'], final_checkpoint=completed == 256)
    return public
