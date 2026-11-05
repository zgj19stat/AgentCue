"""Recompute the numerical comparisons in Figures 4(c) and 6(c)."""
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(name):
    return json.loads((ROOT / name).read_text())


def check_values(parameters, values):
    errors = []
    for value in values:
        i = parameters['worker_ids'].index(value['worker'])
        if value['kind'] == 'B':
            k = parameters['type_keys'].index(value['function'].split('/')[-1])
            activity = parameters['beta'][i] + parameters['gamma'][k]
            affinity = sum(a*b for a, b in zip(parameters['Z'][i], parameters['W'][k]))
        else:
            j = parameters['worker_ids'].index(value['peer'])
            activity = parameters['alpha'][i] + parameters['alpha'][j]
            affinity = sum(a*b for a, b in zip(parameters['Z'][i], parameters['Z'][j]))
        for name, computed in [('activity_term', activity), ('affinity_term', affinity),
                               ('log_fitted_mean', activity + affinity),
                               ('fitted_mean_count', math.exp(activity + affinity))]:
            errors.append(abs(computed - value[name]))
    if not errors or max(errors) > 1e-12:
        raise ValueError('Fitted comparison mismatch')
    return max(errors)


def main():
    longbench = next(s['model'] for s in read('Figures/data/latent_snapshots.json') if s['checkpoint'] == 96)
    lb_error = check_values(longbench, read('Figures/data/summary_selection_case.json')['values'])
    case = read('Figures/data/fateh_pro_case.json')
    fh_error = check_values(read('cases/fateh_parameters.json'), case['comparison'])
    groups = [g for g in read('scores/score_inputs.json')['groups'] if g['benchmark'] == 'FATE-H']
    if len(groups) != 15:
        raise ValueError('Expected 15 FATE-H round/condition outcomes')
    for group in groups:
        verified = next(t['verified'] for t in group['items'] if t['id'] == 'H-044')
        if verified != case['certified_by_replicate'][group['round']][group['arm']]:
            raise ValueError('H-044 outcome mismatch')
        if group['round'] == 'R4' and verified != case['outcome_R4'][group['arm']]['verified']:
            raise ValueError('R4 outcome mismatch')
    print(json.dumps({'status': 'PASS', 'figure_4_max_numeric_error': lb_error,
                      'figure_6_max_numeric_error': fh_error}, indent=2))


if __name__ == '__main__':
    main()
