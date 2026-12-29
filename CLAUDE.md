# Working rules for this repository

Trade Blackbox is a read-only trade recorder and behavior alert tool for discretionary traders: `python/` is the
product, `quantower/` the original C# modules. `docs/roadmap.md` says which stage is current, `docs/vision.md` which
principles and words every screen and text follows.

## Language

- Talk to the owner in Russian. Everything committed is in English, PR texts included, because the repository is
  public. The comments inside `quantower/*.cs` stay in Russian.

## Process

- Propose a plan and wait for the owner's OK before building, also for a fix that changes what the trader sees or
  what counts as a violation: the owner trades with the tool and often corrects the mechanics at this point.
- One stage or fix is one branch and one pull request: `stage-<n>-<slug>`, `fix-<slug>`, `docs-<slug>`,
  `release-<version>`. The owner reviews and merges; the merge is the approval.
- When a task comes with a mock-up, a screenshot or several sources, first name what in them does not agree, with each
  other or with the code.
- Do what was agreed. List other things worth doing at the end and leave them alone.
- Keep status messages short. When something breaks, say what broke, the cause and the fix.
- When the same correction comes a second time, make it last: a test or a check where one can catch it, otherwise a rule
  here. A rule needs a problem that was seen; a new model or an article alone is no reason for one.
- A release pull request also compares `docs/roadmap.md` and `docs/testing.md` with what is released and corrects what is
  out of date.

## Done means

- `bash scripts/check.sh` passes: `ruff check`, `ruff format --check`, `pytest` and the pull request rules. For one
  test file: `python -m pytest tests/test_x.py` in `python/`.
- While working, run the tests of the part you change, and `check.sh` once, before the commit. Check more than that for a
  bug that is hard to reproduce and for a change to the rebuild or the alerts: the trader relies on their numbers.
- `CHANGELOG.md` has an entry under `[Unreleased]` with today's date. Older entries keep their dates, because the
  dates are the project's history.
- The docs the change touches are updated in the same PR. A choice between alternatives, and every new dependency,
  gets a row in `docs/decisions.md`; prefer the standard library. Changed dependencies: run `python scripts/lock.py`.
- A text that promises something the program does not do yet comes with its line in `docs/roadmap.md` in the same pull
  request, and the owner is told so before the merge.
- A change on a screen was looked at in a browser (the `verify` skill).
- Temporary browser profiles and test folders are deleted right after use, also after an error and also in the scratchpad:
  `tmp_path` in tests, `TemporaryDirectory` or `try/finally` in scripts. The browser and its child processes are closed
  first, and a folder that cannot be deleted is reported.
- A Quantower module gets a new version header, with today's date, only when its code changes.

## Facts over guesses

- API behavior counts as known only when recorded frames show it; `docs/api-notes.md` holds each fact with its
  status (`doc`, `sandbox`, `live`). Record first, then write code against a field: guessed names cost several
  broken builds. Where the docs and the frames disagree, the frames win; note it there.

## Safety boundaries

- The tool only reads. It places, changes and cancels no orders and calls no endpoint that does, so a read-only key
  is enough.
- The API key comes from `.env` or the environment. It is not printed, logged, committed or echoed, and
  `Config.__repr__` masks it. The market data socket gets it only in the `Authorization` header of the upgrade
  request (D22), not in a URL, a message or the log.
- Raw logs, CSV output, real account ids and personal data stay out of the repository. Test fixtures are sandbox
  recordings with account, order and fill ids replaced by stable fakes.
- Claude may run the program on the owner's PC against the sandbox (`FP_ENV=sandbox`). Live runs stay with the
  owner. A cloud session cannot reach the firm's hosts and works on recorded fixtures.

## Data principles

- The raw event log (`events_<trading-day>.jsonl`, the prices in `prices_<trading-day>/`) is the source of truth: every
  frame is written as received, and the trades and fills tables are a pure recomputation over it.
- The trading day starts at midnight `America/New_York`, the firm's daily loss reset.
- A row whose numbers cannot be fully trusted is flagged (`incomplete`), not silently reconstructed.
