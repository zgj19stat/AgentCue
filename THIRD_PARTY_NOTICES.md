# Third-party notices

The root MIT license covers original AgentCue code and documentation. It does not replace the licenses of the following materials. Existing copyright and attribution notices remain in the bundled files; additional upstream license copies are provided in `licenses/`.

| Component | Included material and adaptation | Upstream terms |
| --- | --- | --- |
| [LongBench v2 dataset](https://huggingface.co/datasets/zai-org/LongBench-v2) | The 125-question Multi-Doc QA subset, documents, answer key, and derived evaluation inputs under `code/longbench/` and `analysis/`. The data have been selected and converted into task JSON and a SQLite source store. | The dataset card specifies [Apache-2.0](licenses/Apache-2.0.txt). Underlying documents retain their original rights and attribution. |
| [LongBench repository](https://github.com/THUDM/LongBench) | Benchmark source and attribution reference. The repository's code license is distinct from the dataset license. | [MIT — THU-KEG & Zhipu AI](licenses/longbench.txt). |
| [FATE-H](https://github.com/frenzymath/FATE-H/tree/17967b3118082adfba7c5a5fc03b5f4a53717b59) | 100 theorem statements converted into the task records in `code/fate-h/`, with derived scoring and figure inputs in `analysis/`. The original benchmark solutions were not imported into the task set. | [MIT — FrenzyMath](licenses/fate-h.txt). |
| [Mathlib](https://github.com/leanprover-community/mathlib4/tree/8f9d9cff6bd728b17a24e163c9402775d9e6a365) | A generated retrieval index at `code/fate-h/source/.local/mathlib-index.jsonl.gz`, containing declaration names and types from the locked Mathlib source tree. | [Apache-2.0](licenses/mathlib.txt). The license copy is included in `licenses/mathlib.txt`. |
| [DeepSWE](https://github.com/datacurve-ai/deep-swe) | Ten selected task specifications, Dockerfiles, tests, and reference patches in `code/deepswe10/evaluator/`, plus task metadata and derived analysis inputs. | [Apache-2.0](licenses/deep-swe.txt) for Datacurve AI Inc.'s original contributions; upstream projects retain their own licenses. See the bundled [provenance record](code/deepswe10/evaluator/PROVENANCE.md). |

The DeepSWE10 tasks refer to the following upstream projects. License copies correspond to the base commits listed in [`code/deepswe10/source/public/tasks.json`](code/deepswe10/source/public/tasks.json). The full upstream repositories and container images are external dependencies.

| Project | License copies |
| --- | --- |
| [oxvg](https://github.com/noahbald/oxvg) | [MIT](licenses/upstream/noahbald--oxvg--LICENSE) |
| [wasmi](https://github.com/wasmi-labs/wasmi) | [MIT](licenses/upstream/wasmi-labs--wasmi--LICENSE-MIT), [Apache-2.0](licenses/upstream/wasmi-labs--wasmi--LICENSE-APACHE) |
| [Happy DOM](https://github.com/capricorn86/happy-dom) | [MIT](licenses/upstream/capricorn86--happy-dom--LICENSE) |
| [Scriggo](https://github.com/open2b/scriggo) | [BSD-3-Clause](licenses/upstream/open2b--scriggo--LICENSE), [authors](licenses/upstream/open2b--scriggo--AUTHORS) |
| [DynamoDB Toolbox](https://github.com/dynamodb-toolbox/dynamodb-toolbox) | [MIT](licenses/upstream/dynamodb-toolbox--dynamodb-toolbox--LICENSE) |
| [Open Policy Agent](https://github.com/open-policy-agent/opa) | [Apache-2.0](licenses/upstream/open-policy-agent--opa--LICENSE) |
| [Boa](https://github.com/boa-dev/boa) | [MIT](licenses/upstream/boa-dev--boa--LICENSE-MIT), [Unlicense](licenses/upstream/boa-dev--boa--LICENSE-UNLICENSE) |
| [Numba](https://github.com/numba/numba) | [BSD-2-Clause](licenses/upstream/numba--numba--LICENSE), [third-party notices](licenses/upstream/numba--numba--LICENSES.third-party) |
| [Pebble](https://github.com/cockroachdb/pebble) | [BSD-3-Clause](licenses/upstream/cockroachdb--pebble--LICENSE) |

[`licenses/sources.json`](licenses/sources.json) records the source URLs and Git blob identifiers for the copied license files. Models, native CLIs, Lean/Mathlib build environments, fonts, TeX, Poppler, and container images are not distributed by this repository; obtain them separately under their respective terms.
