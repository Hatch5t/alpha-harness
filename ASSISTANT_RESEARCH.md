# Assistant research in Alpha Harness

Codex supplies hypotheses, expressions, interpretations and descriptions. Harness uses its cached catalog, validates requests, runs the existing Quick and Full controller, and assembles dated evidence. The assistant workflow requires a BRAIN sign-in for live simulations and uses zero external AI requests. The offline mode uses synthetic data and can run without signing in. Existing simulation caps, authorization and pause controls still apply. Existing Power Pool tasks can process saved candidates and promotions. New Power Pool ideas enter through the same research controller as Regular ideas.

## Work with Codex

Tell Codex the research purpose, region, universe, delay, potential information sources and the Quick and Full caps. Include any dates or results already inspected. You can ask Codex to open a draft and use **Research Campaigns** or **Power Pool Research** for progress and reports. One example is “Start an offline ownership research draft and add a synthetic candidate with a precise mechanism and a proposed falsification test.” Codex calls the local API directly. “Assistant input needed” means the controller has preserved the results and is waiting for a candidate batch.

| Operation | Local API |
| --- | --- |
| See cached capabilities and budgets | `GET /api/research/options` |
| Preview scope, profile and dataset coverage | `POST /api/research/preview` |
| Create the draft | `POST /api/research` with `assistantInput: true` |
| Add a batch | `PUT /api/research/{id}/assistant-input` |
| Start or manage a campaign | `POST /api/research/{id}/control` |
| Read progress or export the full report | `GET /api/research/{id}` or `GET /api/research/{id}/download` |
| Read the historical library and attempt history | `GET /api/research/library` and `GET /api/research/history` |
| Compare a shortlist of up to eight Power Pool candidates | `POST /api/lab-tasks/power-pool-order` with `alphaIds` |
| Read the six reports from the saved research session | `GET /api/research/archive` |

Send `X-Harness-Client: 1` with local writes. For assistant input, use the report's zero-based `cycle`, then supply `batches` containing `datasetId`, `hypotheses` and `alphas`. Each alpha has an `expression`, a zero-based `hypothesis` index referring to its batch, a `name` and a `description`. Use `fieldReasons`, `parentCandidateId` and `libraryTemplateId` to document decisions and lineage where applicable. Report earlier choices influenced by viewed results in `inspectedPeriods` as `{start, end, source}` rows. Check the running app's `/openapi.json` for the remaining hypothesis fields and request schemas. Replay the exact same input after a lost response. Use a new batch when the existing batch has been evaluated and the controller asks for input.

For a live campaign, the preview must pass cached settings checks. A Power Pool campaign requires the verified Power Pool profile for its scope. The authorization request must match the frozen configuration hash and the approved campaign and account-wide caps. Ask Codex to refresh the research evidence after BRAIN checks and a Portfolio sync. A positive review is a research decision for manual consideration. Native eligibility and the final submission action belong to the platform.

## Library and experiment history

The AIAC import verifies the declarative notebook and the SHA-256 of the original export, then matches every record and settings object by its original index. Twenty expressions and all 100 configurations are stored as imported and unvalidated. The library keeps the original payload and rationale, the parser's declarations, the family and any later assistant-provided parent references. Its USA/TOP1000/Delay 1 records cover five neutralizations per expression. The checked local snapshots of USA/TOP1000 and ASI/MINVOL1M contained none of the 23 referenced fields. Availability, field lag and publication timing still need authoritative scoped evidence. A change in reported holdings need not be a contemporaneous purchase.

The identifier mapping idea in `ai_alpha_comp copy.ipynb` cell 14 uses an institutions4 input. Verify the input and write an aligned hypothesis before testing it. `Aarush_Rajan_Ranjan_AIAC.ipynb` cell 16 appends after the inner loop. The verified import uses the separately expanded 100-record export. The prepared notebook supplies metadata absent from the originals.

The simulation registry preserves the wire request and identifies matching configurations with parsed expressions plus the material settings. Local attempts, shared or reused results, distinct returned alpha IDs and submitted Portfolio members are counted separately. An incomplete batch is reconciled against BRAIN before an uncertain child is considered for settlement. Local syntax and catalog checks can refuse aliases and VECTOR misuse before the attempt reaches BRAIN. A failed compilation, cancellation or ambiguous send leaves the hypothesis untested.

## How to read the evidence

Native checks retain their original result, observation time and source. The report marks numeric passes within 5% of the recorded threshold and requires a check no more than 24 hours old for a positive live review. A changed submitted portfolio or newer check invalidates affected campaign readiness. Power Pool and Regular use independent assessments. Read submitted Power Pool, candidate-to-candidate and production correlations in their own sections. Unmeasured values appear as unknown.

The combination selector compares the existing submitted portfolio, standalone five-basis-point greedy order and feasible sequences of up to three additions. It ranks up to eight shortlisted candidates using the smaller improvement in discovery Sharpe at 2 and 5 bps, with a 0.05 penalty per repeated source family. The estimate uses aligned daily PnL and turnover, equal gross-book allocation and linear costs of 0, 2 and 5 bps. The common dates are split in chronological order, with five observations between ranking and later evaluation. The later evidence is exploratory because the historical shortlist and checks were already known. Native gross snapshots have a separate section.

Campaign estimates also fit a shrunk covariance matrix on pre-validation dates and carry fixed, nonnegative weights into evaluation. The report records beta to the submitted baseline, lag-one autocorrelation, last-20-session volatility, successive regime windows and cost stress. Multiple-testing diagnostics cover candidates recorded by the campaign. Prior external searches and older lab browsing have unknown coverage unless documented. Reusing an inspected period is exploratory regardless of when the plan was saved.

The IIITH reversal prototype takes an aligned adjusted-close panel, normalizes long and short weights to unit gross exposure, delays execution by one close, and charges drift-adjusted turnover including opening and liquidation. Its tests verify timing and arithmetic on synthetic prices. The chronological split and training-only estimation follow the regression coursework. The fraud notebook's full-sample scaling was excluded.

## Build and reproduce locally

The isolated preview can run alongside a desktop installation on port 8000. Run these commands from the repository root after setting `WORLDQUANT_WORKSPACE` to the workspace containing the local archives and staging directory. Install the release wheel in the staging directory's `runtime` folder with `uv pip install --target`.

```sh
ws="${WORLDQUANT_WORKSPACE:?Set the path to the local research workspace}"
repo="$PWD"
out="$ws/output/assistant-pipeline-20261130"

ALPHA_HARNESS_DATA_DIR="$out" PYTHONPATH="$out/runtime" \
  "$repo/backend/.venv/bin/python" -m uvicorn alpha_harness.main:app \
  --host 127.0.0.1 --port 8002
```

The staged instance contains the library and report archive. Its private data folder is independent of the desktop installation. The replay works with the same saved inputs and produces the same JSON bytes.

```sh
PYTHONPATH="$repo/backend/src" "$repo/backend/.venv/bin/python" \
  -m alpha_harness.research.replay \
  "$ws/output/power-pool-quality-20261130" \
  "$out/portfolio-input.json.gz" "$out/candidate-report.json"

legacy="$ws/output/notebook-integration-20261130"
PYTHONPATH="$repo/backend/src" "$repo/backend/.venv/bin/python" \
  -m alpha_harness.research.library "$out/harness.db" \
  "$legacy/aiac-legacy-templates.ipynb" "$legacy/legacy-research.json" \
  "$ws/AIACv2_v1/alphas.json"
```

The import snapshots its target before migration. Use the staged database above when verifying the import. For packaging, run the repository's codegen check and frontend build, stamp a version in a release copy with `uv version --frozen` and run `uv build --wheel` and `uv export --frozen --no-dev --no-emit-project`. The wheel serves the built UI and API together.
