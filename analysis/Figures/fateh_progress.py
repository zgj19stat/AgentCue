"""Render FATE-H outcomes, progress, and a recorded sub-task choice in Pro.

All numerical observations and case evidence are loaded from the included JSON.
No model requests, Lean checks, experiment execution, or fitting are performed.
"""
import argparse
import textwrap
from pathlib import Path

import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle, FancyArrowPatch

from _plot_style import O, ld, COL, NAMES, MARK, LS, INK, plt

DISPLAY_ARMS = ['pro', 'base', 'history']


def progress_statistics(data=None):
    if data is None:
        data = ld('fateh_progress.json')
    checkpoints = np.asarray(data['checkpoints'], dtype=int)
    if data['denominator'] != 100 or checkpoints.tolist() != list(range(64, 257, 32)):
        raise ValueError('Expected all 100 theorems at seven observed checkpoints.')
    if len(data['replicates']) != 5 or len(set(data['replicates'])) != 5:
        raise ValueError('Expected five distinct matched teams.')
    common = np.asarray(data['common_solved'], dtype=int)
    statistics = {}
    for arm in DISPLAY_ARMS:
        counts = np.asarray(data['solved_by_arm'][arm], dtype=float)
        if counts.shape != (5, 7) or not np.isfinite(counts).all():
            raise ValueError(f'Invalid replicate/checkpoint matrix for {arm}.')
        if ((counts < 0) | (counts > 100)).any():
            raise ValueError(f'Counts exceed the fixed theorem denominator for {arm}.')
        if not np.equal(counts, np.floor(counts)).all():
            raise ValueError(f'Expected integer certified-theorem counts for {arm}.')
        if not np.array_equal(counts[:, 0], common):
            raise ValueError(f'The common prefix differs for {arm}.')
        percentages = counts * 100.0 / data['denominator']
        statistics[arm] = {
            'mean': percentages.mean(axis=0),
            'sample_sd': percentages.std(axis=0, ddof=1),
        }
    return checkpoints, statistics


def subject_statistics(data):
    groups = data['subject_groups']
    if len(groups) != 7 or sum(g['n'] for g in groups) != data['denominator']:
        raise ValueError('Expected seven disjoint subject groups covering 100 tasks.')
    task_ids = [task for group in groups for task in group['task_ids']]
    if len(task_ids) != 100 or len(set(task_ids)) != 100:
        raise ValueError('Subject groups must partition the fixed theorem set.')
    statistics = {}
    for arm in DISPLAY_ARMS:
        mean, sd = [], []
        for group in groups:
            counts = np.asarray(group['guidelines'][arm]['counts'], dtype=float)
            if counts.shape != (5,) or ((counts < 0) | (counts > group['n'])).any():
                raise ValueError(f'Invalid subject counts for {arm}.')
            values = counts * 100.0 / group['n']
            mu, spread = values.mean(), values.std(ddof=1)
            if not np.isclose(mu, group['guidelines'][arm]['mean_pct']):
                raise ValueError('Saved subject mean disagrees with replicate counts.')
            if not np.isclose(spread, group['guidelines'][arm]['sd_pct']):
                raise ValueError('Saved subject SD disagrees with replicate counts.')
            mean.append(mu)
            sd.append(spread)
        statistics[arm] = (np.asarray(mean), np.asarray(sd))
    return statistics


def draw_subjects(ax, data):
    groups = data['subject_groups']
    stats = subject_statistics(data)
    positions = np.asarray([0, 1, 2, 3, 5, 6, 7], dtype=float)
    for offset, arm in zip([-.22, 0, .22], DISPLAY_ARMS):
        mean, sd = stats[arm]
        ax.errorbar(mean, positions+offset, xerr=sd, color=COL[arm],
                    marker=MARK[arm], linestyle='none', markersize=5.1,
                    capsize=3, elinewidth=1.25, capthick=1.15, zorder=4)
    labels = []
    for group in groups:
        name = group['subject']
        if name == 'Other Topics':
            name = ('Other abstract' if group['major'] == 'Abstract Algebra'
                    else 'Other commutative')
        elif name == 'Dimension Theory and Smoothness':
            name = 'Dimension & smoothness'
        else:
            name = name.replace('Theory', 'theory')
        labels.append(f"{name} (n={group['n']})")
    ax.set_yticks(positions, labels)
    ax.tick_params(axis='y', length=0, pad=8, labelsize=10.7)
    ax.set_ylim(7.65, -1.1)
    ax.set_xlim(0, 102)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.set_xlabel('Certified theorems (%)', labelpad=8)
    ax.spines['left'].set_visible(False)
    ax.grid(axis='x', color='#e7ebee', linewidth=.7)
    ax.set_axisbelow(True)
    transform = ax.get_yaxis_transform()
    ax.text(-.78, -.80, groups[0]['major'], transform=transform,
            fontsize=11, weight='bold', ha='left', va='center')
    ax.text(-.78, 4.20, groups[4]['major'], transform=transform,
            fontsize=11, weight='bold', ha='left', va='center')


def draw_progress(ax, checkpoints, statistics):
    late = checkpoints >= 128
    for arm in DISPLAY_ARMS:
        mean, sd = statistics[arm]['mean'], statistics[arm]['sample_sd']
        ax.fill_between(checkpoints[late], mean[late]-sd[late], mean[late]+sd[late],
                        color=COL[arm], alpha=.10, linewidth=0, zorder=2)
        ax.plot(checkpoints[late], mean[late], color=COL[arm], linestyle=LS[arm],
                marker=MARK[arm], markersize=5, linewidth=2, zorder=4)
    ax.set_xlim(125, 260)
    ax.set_ylim(50, 85)
    ax.set_xticks(checkpoints[late])
    ax.set_yticks([50, 60, 70, 80, 85])
    ax.set_ylabel('Certified theorems (%)', labelpad=7)
    ax.set_xlabel('Valid sessions', labelpad=8)
    ax.grid(axis='y', color='#e7ebee', linewidth=.7)
    ax.set_axisbelow(True)
    inset = ax.inset_axes([.56, .075, .40, .33])
    inset.set_facecolor('white')
    for arm in DISPLAY_ARMS:
        mean, sd = statistics[arm]['mean'], statistics[arm]['sample_sd']
        inset.fill_between(checkpoints, mean-sd, mean+sd, color=COL[arm],
                           alpha=.08, linewidth=0)
        inset.plot(checkpoints, mean, color=COL[arm], linestyle=LS[arm],
                   marker=MARK[arm], markersize=2.1, linewidth=1.0)
    inset.add_patch(Rectangle((128, 50), 128, 35, facecolor='#bac3cc',
                             alpha=.18, edgecolor='#677888', linewidth=.6))
    inset.set_xlim(60, 260)
    inset.set_ylim(0, 100)
    inset.set_xticks([64, 256])
    inset.set_yticks([0, 100])
    inset.tick_params(labelsize=7, length=2, pad=1)
    inset.set_title('Full trajectory', fontsize=8, pad=3)


def box(ax, x, y, width, height, text, fontsize=10.7, color=INK,
        weight='normal'):
    ax.add_patch(Rectangle((x, y), width, height, facecolor='white',
                           edgecolor='#a8b2bb', linewidth=1))
    ax.text(x+width/2, y+height/2, text, ha='center', va='center',
            fontsize=fontsize, color=color, weight=weight, linespacing=1.25)


def arrow(ax, start, end):
    ax.add_patch(FancyArrowPatch(start, end, arrowstyle='-|>',
                                mutation_scale=11, color='#71808c',
                                linewidth=1.1, connectionstyle='arc3'))


def draw_pro_choice(ax, case):
    """Draw the archived local comparison, the choice, and the proof it joins."""
    assert case['case']['arm'] == 'pro' and case['case']['task'] == 'H-044'
    outcome = case['outcome_R4']
    assert outcome['pro']['verified'] is True
    assert outcome['base']['verified'] is False and outcome['history']['verified'] is False
    values = {v['function']: v for v in case['comparison'] if v['kind'] == 'B'}
    for v in values.values():
        assert abs(v['activity_term'] - v['recomputed_activity']) < 1e-12
        assert abs(v['affinity_term'] - v['recomputed_affinity']) < 1e-12
        assert abs(v['fitted_mean_count'] - v['recomputed_mean']) < 1e-9
    worker = case['case']['worker']
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis('off')
    ax.text(.005, .94, f"W{worker}'s local comparison", weight='bold', fontsize=11.6)
    # The two terms are on the log scale; the last column is exp(their sum).
    columns = [.005, .140, .238, .345]
    headers = ['Task type', 'Activity\nterm', 'Affinity\nterm', 'Fitted participation\nmean']
    for x, label in zip(columns, headers):
        ax.text(x, .755, label, fontsize=10.2, va='bottom', linespacing=1.15,
                ha='left' if x == columns[0] else 'center', color=INK)
    ax.plot([.005, .41], [.735, .735], color='#b8c1c9', linewidth=.8)
    for y, kind in [(.60, 'derive'), (.41, 'retrieve')]:
        value = values[kind]
        color = COL['pro'] if kind == 'derive' else '#5b6c79'
        ax.text(columns[0], y, kind.capitalize(), fontsize=11.3,
                color=color, weight='bold' if kind == 'derive' else 'normal')
        for x, key in zip(columns[1:], ['activity_term', 'affinity_term', 'fitted_mean_count']):
            ax.text(x, y, f"{value[key]:.3f}".replace('-', '\u2212'), ha='center',
                    fontsize=11.3, color=color)
    ax.plot([.005, .41], [.345, .345], color='#b8c1c9', linewidth=.8)
    ax.text(.2075, .20, 'Higher derive mean, lower derive affinity',
            ha='center', fontsize=10.4, color=INK)
    # Choice and checked inputs, then the integration that closes the theorem.
    box(ax, .44, .55, .21, .32,
        f'W{worker} chooses derive\n19 elements per\nminimal polynomial',
        fontsize=10.5, color=COL['pro'], weight='bold')
    box(ax, .44, .07, .21, .30,
        "W19's checked component\n$q^{19}-q$ elements of degree 19", fontsize=10.2)
    box(ax, .685, .34, .125, .32, 'W12 integrates\nall components', fontsize=10.5)
    box(ax, .838, .34, .158, .32, 'H-044\nOriginal theorem\ncertified',
        fontsize=10.6, color=COL['pro'], weight='bold')
    ax.text(.917, .17, 'Base, History only:\nnot certified', ha='center', va='center',
            fontsize=9.6, color='#6e7781', linespacing=1.2)
    arrow(ax, (.415, .61), (.433, .69))
    arrow(ax, (.545, .375), (.545, .545))
    arrow(ax, (.656, .71), (.680, .58))
    arrow(ax, (.656, .22), (.680, .42))
    arrow(ax, (.814, .50), (.833, .50))


def render(output_dir=O, png=None):
    data = ld('fateh_progress.json')
    checkpoints, statistics = progress_statistics(data)
    fig = plt.figure(figsize=(11.7, 7.8))
    fig.legend([Line2D([0], [0], color=COL[a], marker=MARK[a], linestyle=LS[a],
                       linewidth=1.8, markersize=5) for a in DISPLAY_ARMS],
               [NAMES[a] for a in DISPLAY_ARMS], loc='upper center',
               bbox_to_anchor=(.60, .995), ncol=3, frameon=False, fontsize=11.4,
               handlelength=2.0, columnspacing=2.0)
    fig.text(.035, .905, '(a) Final certification by subject', weight='bold', size=14)
    fig.text(.58, .905, '(b) Certification progress', weight='bold', size=14)
    left = fig.add_axes([.245, .52, .27, .34])
    right = fig.add_axes([.65, .52, .315, .34])
    draw_subjects(left, data)
    draw_progress(right, checkpoints, statistics)
    fig.text(.035, .415, '(c) A recorded sub-task choice', weight='bold', size=14)
    fig.text(.965, .415, 'R4 · AgentCue Pro', ha='right',
             fontsize=11.2, color=INK)
    case_ax = fig.add_axes([.035, .055, .93, .31])
    draw_pro_choice(case_ax, ld('fateh_pro_case.json'))

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    pdf = output_dir/'fateh_progress.pdf'
    fig.savefig(pdf, bbox_inches='tight', pad_inches=.08,
                metadata={'Title': 'FATE-H outcomes, progress, and a recorded sub-task choice'})
    if png is not None:
        png = Path(png)
        png.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(png, dpi=180, bbox_inches='tight', pad_inches=.08)
    plt.close(fig)
    return pdf, statistics


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=O)
    parser.add_argument('--png', type=Path, help='Optional preview PNG path.')
    args = parser.parse_args()
    pdf, statistics = render(args.output_dir, args.png)
    print(pdf)
    for arm in DISPLAY_ARMS:
        print(f"{NAMES[arm]}: {statistics[arm]['mean'][-1]:.2f} "
              f"+/- {statistics[arm]['sample_sd'][-1]:.2f}%")
