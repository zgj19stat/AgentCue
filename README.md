# AgentCue

Code and final experimental results for **AgentCue: Statistical Summaries for Guiding Decentralized Multi-Agent Self-Organization**.

**Authors:** Guojun Zhu<sup>1,2</sup>, Xinyou Chen<sup>3</sup>, Kejian Zhang<sup>2</sup>, Sanguo Zhang<sup>1</sup>, Zhi Zhang<sup>4</sup>, Doudou Zhou<sup>2,*</sup>

<sup>1</sup> School of Mathematical Sciences, University of Chinese Academy of Sciences<br>
<sup>2</sup> Department of Statistics and Data Science, National University of Singapore<br>
<sup>3</sup> Department of Statistics and Data Science, Tsinghua University<br>
<sup>4</sup> Department of Statistics and Data Science, University of California, Los Angeles

<sup>*</sup> Corresponding author: [Doudou Zhou](mailto:ddzhou@nus.edu.sg)

[Paper (arXiv v2)](https://arxiv.org/abs/2610.16621v2) · [PDF](https://arxiv.org/pdf/2610.16621v2) · [Results](results/scores.md) · [Reproduction](analysis/README.md) · [MIT license](LICENSE)

AgentCue fits a latent-space model to a team's participation and collaboration counts. Workers combine its activity and affinity summaries with the current shared board when choosing tasks and collaborators.

```mermaid
flowchart LR
    W[Workers] --> B[Shared board]
    B --> C[Participation and collaboration counts]
    C --> E[Latent-space estimator]
    E --> S[Statistical summary]
    S --> W
```

| Directory | Contents |
| --- | --- |
| [code/](code/README.md) | Method implementations, benchmark prompts, task assets, and evaluation components for LongBench v2, FATE-H, and DeepSWE10. |
| [analysis/](analysis/README.md) | Numerical inputs and code to reproduce the tables, figures, and fitted comparisons. |
| [results/](results/) | Result tables and manuscript figures. |

## Reproduce

Python 3.10+ is sufficient for the tables:

```sh
python3 -B analysis/reproduce.py --mode tables --output ../agentcue-tables
```

For figures and estimator checks, install `analysis/requirements.txt`, pdfLaTeX, and Poppler, then run:

```sh
python3 -B analysis/reproduce.py --output ../agentcue-full-output
```

Both commands use the included numerical inputs. Model access is not needed. See the [code guide](code/README.md) for the reference components and benchmark dependencies.

## Citation

```bibtex
@misc{zhu2026agentcue,
  title = {AgentCue: Statistical Summaries for Guiding Decentralized Multi-Agent Self-Organization},
  author = {Guojun Zhu and Xinyou Chen and Kejian Zhang and Sanguo Zhang and Zhi Zhang and Doudou Zhou},
  year = {2026},
  eprint = {2610.16621},
  archivePrefix = {arXiv},
  primaryClass = {cs.MA},
  url = {https://arxiv.org/abs/2610.16621v2}
}
```

Original AgentCue code is MIT licensed. Benchmark assets and dependencies retain their upstream licenses; see [third-party notices](THIRD_PARTY_NOTICES.md).
