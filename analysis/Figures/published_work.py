"""Draw the published-work counts for each replicate and guideline."""
import argparse
from pathlib import Path

from _plot_style import ARMS, COL, NAMES, ld, np, plt


def draw(output_dir):
    rows = ld("published_work.json")["rows"]
    replicates = [f"R{i}" for i in range(1, 6)]
    plt.rcParams.update({"font.size": 12})
    fig = plt.figure(figsize=(7.5, 8.2))
    grid = fig.add_gridspec(3, 2, height_ratios=[.85, 1, 1])
    axes = [
        fig.add_subplot(grid[0, :]),
        fig.add_subplot(grid[1, 0]),
        fig.add_subplot(grid[1, 1]),
        fig.add_subplot(grid[2, 0]),
        fig.add_subplot(grid[2, 1]),
    ]
    fig.subplots_adjust(left=.085, right=.985, bottom=.065, top=.88,
                        hspace=.47, wspace=.21)
    width = .24
    hatches = {"base": "", "pro": "//", "history": ".."}
    for ax, field, title in zip(
        axes,
        ["works", "extract", "compare", "inference", "review"],
        ["(a) Published works", "(b) Extract", "(c) Compare",
         "(d) Inference", "(e) Review"],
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
                edgecolor="white", linewidth=.6, hatch=hatches[guideline],
            )
            if field == "works":
                ax.bar_label(bars, padding=3, fontsize=10.5)
        ax.set_title(title, loc="left", fontsize=12.5, weight="bold", pad=9)
        ax.set_xticks(np.arange(5), replicates)
        ax.set_xlim(-.6, 4.6)
        ax.set_ylim(0, 460 if field == "works" else 160)
        ax.set_yticks([0, 200, 400] if field == "works" else [0, 40, 80, 120, 160])
        ax.grid(axis="y", color="#e7ebee", linewidth=.7)
        ax.set_axisbelow(True)
    for ax in (axes[0], axes[1], axes[3]):
        ax.set_ylabel("Count", labelpad=6)
    for ax in axes[-2:]:
        ax.set_xlabel("Replicate", labelpad=6)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=3, frameon=False,
               fontsize=11.5, bbox_to_anchor=(.53, .978), columnspacing=1.1)
    output_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_dir / "published_work.pdf", bbox_inches="tight", pad_inches=.08)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent)
    draw(parser.parse_args().output_dir)
