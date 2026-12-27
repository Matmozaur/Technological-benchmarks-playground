# website — published agentic_dev results

<https://matmozaur.github.io/Technological-benchmarks-playground/>

A static site (stdlib Python, no JavaScript, no model calls) with a main page
(rankings and a summary of every run) and one page per run. It covers agentic_dev only.

**`published/` decides what is on the site.** One directory per run, nothing else is read.

```bash
cd website
make add RUN=20261226-223747-meeting-rooms   # copy a finalized run into published/
make serve                                   # preview on http://localhost:8000
git add published && git commit && git push  # the site is built from main on GitHub
make deploy                                  # test, then start the deployment
```

To take a run off the site, delete its directory in `published/`, commit, push and deploy
again (it stays in the history of `main`).

`make add` needs a run finished by `/bench-qa`. If the run was finalized by an older
version, it asks you to regenerate it with `python3 -m agentic_bench finalize <run_id>` (free).

## What gets published

| File in `published/<run_id>/` | Use |
| --- | --- |
| `report.html` | The run page, as it is, plus one link back to the main page |
| `results.json` | Values for the rankings and summaries |
| `run.json` | Date, models and technology names; `make add` drops the local spec path |

Logs, evidence, specs and harness files are never copied, and `.gitignore` keeps them
out even if you drop in a whole run directory. The report does list the spec's
requirements, **including implied ones the builders were not shown**. Once those are
public, a builder with web access could find them, so think twice before reusing that spec.

## How the rankings work

Each measure has its own ranking; there is no overall one. Runs differ in task, models
and line-up, so a value is first compared with the best of its own run, then averaged
over the runs a technology took part in: points behind the best for scores, times
worse than the best (geometric mean) for costs and performance. Missing values are left
out, and "1 of 2 runs" marks a technology that some runs did not measure.

## Deployment

`make deploy` starts the workflow [website.yml](../.github/workflows/website.yml), which tests and
builds the site from `main` and publishes it to GitHub Pages. It needs the GitHub CLI (`gh`) and refuses
to start while changes are not committed and pushed. A push alone never publishes anything.
