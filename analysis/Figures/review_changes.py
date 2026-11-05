"""Draw answer changes after reviews initiated after the shared warm-up stage."""
import argparse
from pathlib import Path

from _plot_style import ARMS, COL, NAMES, ld, np, plt


def draw(output_dir):
    rows = ld("review_changes.json")["rows"]
    replicates = [f"R{i}" for i in range(1, 6)]
    plt.rcParams.update({"font.size": 12.5})
    fig, axes = plt.subplots(1, 2, figsize=(9.4, 4.3), sharey=True)
    fig.subplots_adjust(left=.075, right=.99, bottom=.17, top=.78, wspace=.16)
    width = .24
    hatches = {"base": "", "pro": "//", "history": ".."}
    for ax, field, title in zip(
        axes,
        ["wrong_to_right", "right_to_wrong"],
        ["(a) Wrong-to-right changes", "(b) Right-to-wrong changes"],
    ):
        for index, guideline in enumerate(ARMS):
            values = [
                next(r[field] for r in rows
                     if r["guideline"] == guideline and r["replicate"] == replicate)
                for replicate in replicates
            ]
            bars = ax.bar(
                np.arange(5) + (index - 1) * width, values, width,
                label=NAMES[guideline], color=COL[guideline],
                edgecolor="white", linewidth=.7, hatch=hatches[guideline],
            )
            ax.bar_label(bars, padding=3, fontsize=12)
        ax.set_title(title, loc="left", fontsize=13, weight="bold", pad=15)
        ax.set_xticks(np.arange(5), replicates)
        ax.set_xlabel("Replicate", labelpad=7)
        ax.set_ylim(0, 11.5)
        ax.set_yticks(range(0, 11, 2))
        ax.set_xlim(-.6, 4.6)
        ax.grid(axis="y", color="#e7ebee", linewidth=.7)
        ax.set_axisbelow(True)
    axes[0].set_ylabel("Number of answer changes", labelpad=9)
    axes[1].tick_params(labelleft=True)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=3, frameon=False,
               fontsize=13, bbox_to_anchor=(.53, .99), columnspacing=1.8)
    output_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_dir / "review_changes.pdf", bbox_inches="tight", pad_inches=.08)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent)
    draw(parser.parse_args().output_dir)
