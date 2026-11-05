# Stylized loop of Section 3.4: one worker, two task types, cumulative counts.
import numpy as np, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams.update({"font.size": 10, "axes.labelsize": 10, "xtick.labelsize": 9, "ytick.labelsize": 9,
                     "pdf.fonttype": 42, "ps.fonttype": 42, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.edgecolor": "#52514e", "xtick.color": "#52514e", "ytick.color": "#52514e"})
AGENTCUE = "#216e8f"   # color of AgentCue in Figure answer_progress
GRAY = "#52514e"
rng = np.random.default_rng(7)
DU, N, T, R = 0.4, 32, 100, 30   # u_i1 - u_i2, participations per checkpoint, checkpoints, runs
sig = lambda x: 1 / (1 + np.exp(-x))

def run(omega):
    paths = []
    for _ in range(R):
        n1, n = float(rng.binomial(N, 0.5)), float(N)   # start: 32 participation counts, each task type with probability 1/2
        traj = [n1 / n]
        for _ in range(1, T):
            p = np.clip(n1 / n, 1e-6, 1 - 1e-6)
            prob = sig(omega * np.log(p / (1 - p)) + DU)   # choice rule (eq:choice-rule) with p in place of pi-hat
            n1 += rng.binomial(N, prob); n += N
            traj.append(n1 / n)
        paths.append(traj)
    return np.array(paths)

cases = [(0.5, r"$\omega=0.5$: stable fixed point"), (1.0, r"$\omega=1$: slow drift"), (2.0, r"$\omega=2$: lock-in")]
fig, axs = plt.subplots(1, 3, figsize=(7.4, 2.25), sharey=True)
x = np.arange(1, T + 1)
for ax, (omega, title) in zip(axs, cases):
    P = run(omega)
    for path in P:
        ax.plot(x, path, color=AGENTCUE, lw=0.8, alpha=0.45)
    ax.axhline(sig(DU), color=GRAY, ls=":", lw=1)
    ax.text(T, sig(DU) - 0.02, "without statistical summary", ha="right", va="top", fontsize=8, color=GRAY, bbox=dict(facecolor="white", edgecolor="none", pad=0.3, alpha=0.85))
    if omega != 1:
        fp = sig(DU / (1 - omega))
        ax.axhline(fp, color=GRAY, ls="--", lw=1)
        if omega < 1:
            ax.text(T, fp + 0.02, "stable fixed point", ha="right", va="bottom", fontsize=8, color=GRAY, bbox=dict(facecolor="white", edgecolor="none", pad=0.3, alpha=0.85))
        else:
            ax.text(T, fp - 0.02, "unstable fixed point", ha="right", va="top", fontsize=8, color=GRAY, bbox=dict(facecolor="white", edgecolor="none", pad=0.3, alpha=0.85))
    ax.set_title(title, fontsize=10, loc="left")
    ax.set_xlabel(r"checkpoint $t$")
    ax.set_xlim(1, T); ax.set_ylim(-0.02, 1.02)
    print(f"omega={omega}: final mean {P[:, -1].mean():.3f}, sd {P[:, -1].std():.3f}, locked below 1/2: {(P[:, -1] < 0.5).sum()}/{R}, value at t={T}: fixed point {sig(DU/(1-omega)) if omega!=1 else float('nan'):.3f}")
axs[0].set_ylabel("observed participation\n" + r"share $p_{i1}^{(t)}$", labelpad=4)
fig.tight_layout()
fig.savefig("toy_loop.pdf")
