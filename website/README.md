# website — published agentic_dev results

<https://matmozaur.github.io/Technological-benchmarks-playground/>

A static site (stdlib Python, no JavaScript, no model calls) with three kinds of page,
covering agentic_dev only:

* **Main page**: buttons to every task dashboard, the median QA score of every
  technology on every task with its position within the task (rows ordered by the mean
  of those scores, which is not shown), and one card per task with a few highlights.
* **Task dashboard** (`tasks/<spec>/`): all published runs of that task combined by
  median, every measure ranked on its own as bars, best first, and links to the runs.
* **Run page** (`runs/<date>-<task>/`): the run's own report.

**`published/` decides what is on the site.** One directory per run, nothing else is read.

```bash
cd website
make add RUN=20261226-223747-meeting-rooms   # copy a finalized run into published/20261226-meeting-rooms/
make serve                                   # preview on http://localhost:8000
git add published && git commit && git push  # the site is built from main on GitHub
make deploy                                  # test, then start the deployment
```

A directory is named after the run id without its time of day; a second run of a task on
the same day gets `-2`. `run.json` keeps the full run id.

To take a run off the site, delete its directory in `published/`, commit, push and deploy
again (it stays in the history of `main`).

`make add` needs a run finished by `/bench-qa`. If the run was finalized by an older
version, it asks you to regenerate it with `python3 -m agentic_bench finalize <run_id>` (free).

## What gets published

| File in `published/<date>-<task>/` | Use |
| --- | --- |
| `report.html` | The run page, as it is, plus links back to the main page and the task dashboard |
| `results.json` | Values for the summary and the task dashboards |
| `run.json` | Date, models and technology names; `make add` drops the local spec path |

Logs, evidence, specs and harness files are never copied, and `.gitignore` keeps them
out even if you drop in a whole run directory. The report does list the spec's
requirements, **including implied ones the builders were not shown**. Once those are
public, a builder with web access could find them, so think twice before reusing that spec.

## How runs are combined

Runs are grouped by task (the spec's name). On a task's dashboard each technology's
value is the median over the runs of that task it took part in; missing values are
left out, and times-worse ratios are recomputed from the medians. With one run, the
values are that run's. Different tasks are never mixed into one number: the main page
shows them side by side, and there is no overall ranking.

## Deployment

`make deploy` starts the workflow [website.yml](../.github/workflows/website.yml), which tests and
builds the site from `main` and publishes it to GitHub Pages. It needs the GitHub CLI (`gh`) and refuses
to start while changes are not committed and pushed. A push alone never publishes anything.
