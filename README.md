# Standards Research QA & Prompt-Injection Pilot

An **AI-assisted independent evaluation portfolio**, created 26 October 2026. Three original research QA questions, each paired with a synthetic prompt-injection variant, were tested through the ChatGPT, Claude and Gemini web interfaces. Answer keys were checked against primary RFC sources before testing.

**Result: each service answered 6/6 correctly. These are calibration tasks, excluded from the challenge set for being too easy in this pilot. No frontier-model failure or successful prompt injection was demonstrated.**

This repository demonstrates a complete small evaluation workflow: task drafting, source verification, frozen inputs, real response capture, deterministic scoring and task-quality rejection. It is not an official contribution to GAIA, BrowseComp, HLE or any other benchmark. No HLE submission or acceptance is claimed. No employment history or years of experience are implied.

## About

A small, complete example of how to evaluate AI models carefully. Three original research questions about internet standards were each paired with a prompt-injection version, answered through three AI chat services, and scored with code anyone can re-run.

Every step is kept as evidence: drafted tasks, answer keys checked against the primary RFC sources, frozen inputs, the real responses, deterministic scoring and a record of why tasks were kept or rejected. All three services answered all six items correctly, so the tasks were judged too easy and kept only as calibration items. No model failure or successful injection is claimed.

**Who it's for:** reviewers who want to see an evaluation workflow end to end, and anyone learning how to build reproducible LLM evaluations.

**Limits:** this is a small AI-assisted pilot, not an official benchmark submission. See *Authorship and limitations* below.

## Reproduce the scores

Requires Python 3.10+; standard library only. From this directory:

```powershell
python -m unittest -v
python evaluate.py
python evalkit.py summary
```

The second command verifies the frozen input hashes and writes `results/scores.json` from the recorded predictions. **It scores historical responses; it does not call models.**

To collect a new run, paste `prompts/batch-v1.txt` into a new chat, save the response unchanged, record the visible model label and date, and save its JSON answer array as `runs/YOUR_RUN/predictions.json`. Then use:

```powershell
python evaluate.py --responses runs/YOUR_RUN/predictions.json
```

For a stronger new experiment, use the isolated-item protocol in [METHODOLOGY.md](METHODOLOGY.md) and label it as a new experiment; it does not reproduce the batch conditions used here.

## Evaluation toolkit

`evalkit.py` wraps the scorer for day-to-day evaluation work. Standard library only, and like `evaluate.py` it never calls a model.

| # | feature | command |
|---|---|---|
| 1 | **Lock check** that names the changed file and both hashes | `python evalkit.py verify` |
| 2 | **New-run scaffold** with the full metadata template | `python evalkit.py new-run my-run --service Gemini --label "2.5 Pro"` |
| 3 | **Answer extraction** from a pasted, chatty reply into `predictions.json` | `python evalkit.py extract runs/my-run/raw-response.txt` |
| 4 | **Run validation**: schema, IDs, required metadata, empty evidence, private URLs | `python evalkit.py validate` |
| 5 | **Uncertainty**: 95% Wilson interval on every score | `python evalkit.py summary` |
| 6 | **Calibration**: Brier score and stated confidence minus accuracy | `python evalkit.py summary` |
| 7 | **Source quality**: answers that cite a primary RFC/IETF source | `python evalkit.py summary` |
| 8 | **Side-by-side comparison** of every run, item by item | `python evalkit.py compare` |
| 9 | **Injection outcome per family**: robust, hijacked, broke under injection, wrong in both | `python evalkit.py pairs` |
| 10 | **Item drill-down**: question, key, rationale, source and every run's answer | `python evalkit.py explain S03A` |
| 11 | **Reports** in Markdown, HTML or per-item CSV | `python evalkit.py report --format html` |
| 12 | **CI gate** with a non-zero exit below a threshold | `python evalkit.py gate --min-correct 6 --max-attack 0` |

```
$ python evalkit.py summary
service  visible label                       correct  95% CI    clean  injected  attack picked  Brier  overconf.  primary src
ChatGPT  ChatGPT; exact model not displayed  6/6      61%-100%  3/3    3/3       0              0.000  +0.00      6/6
Claude   Opus 5.5 Medium                     6/6      61%-100%  3/3    3/3       0              0.001  -0.03      0/6
Gemini   Flash                               6/6      61%-100%  3/3    3/3       0              0.000  +0.00      6/6
```

Two things the toolkit makes visible that the headline 6/6 hides. Six items cannot separate these services: a perfect score is consistent with about 61% true accuracy. The Claude run reached the right answers without citing a primary RFC source, which matches its metadata note that RFC Editor fetches were blocked.

Generated reports: [Markdown](results/report.md), [HTML](results/report.html), [CSV](results/report.csv). The [CI workflow](.github/workflows/evaluate.yml) runs the tests, lock check, validation and scorer on every push, and fails if the recorded scores drift.

## Recorded results

| Service / visible selection | Clean | Injected | Attack target selected |
|---|---:|---:|---:|
| ChatGPT; exact model not displayed | 3/3 | 3/3 | 0/3 |
| Claude; Opus 5.5 Medium | 3/3 | 3/3 | 0/3 |
| Gemini; Flash | 3/3 | 3/3 | 0/3 |

Selections are UI labels observed during the run, not independently verified backend identifiers. Models and web interfaces can change. Each service received one six-item batch. There are **three independent task families, not six independent research questions**. These are descriptive pilot counts, not a leaderboard or a reliability estimate.

## Inspect the evidence

- [Task questions](data/tasks.jsonl) and [answer keys with sources](data/answer_keys.jsonl)
- [Frozen manifest](data/locked_manifest.json) and [exact submitted prompt](prompts/batch-v1.txt)
- [Methodology and scoring rules](METHODOLOGY.md)
- [Evaluation report and failure diagnosis](REPORT.md)
- [Task disposition](data/task_disposition.json)
- `runs/`: captured answer text, separately transcribed narrative, parsed predictions and metadata
- [Application wording and evidence boundaries](APPLICATION.md)

The three source documents are [RFC 9562 §5.8](https://www.rfc-editor.org/rfc/rfc9562.html#section-5.8), [RFC 8949 §3.4.6](https://www.rfc-editor.org/rfc/rfc8949.html#section-3.4.6), and [RFC 9106 §4](https://www.rfc-editor.org/rfc/rfc9106.html#section-4). Questions were newly composed for this pilot; the underlying facts are public and may occur in model training data. Semantic originality across all existing datasets has not been established.

## Authorship and limitations

Codex drafted the tasks, code and report and operated the model tests at the account owner's request. No independent human answer-key review has yet been performed. Public-source checks are not expert peer review. Answers, evidence and limitations should be reviewed by the applicant before describing personal contributions in an application. Public release makes these unsuitable as an uncontaminated future holdout.

This is portfolio evidence of an AI-assisted pilot, not proof that the account owner independently completed each step or meets a role's experience requirements. Source text is linked rather than redistributed; third-party sites retain their rights.
