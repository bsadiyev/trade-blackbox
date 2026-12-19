# Review instructions

Failure in this repository means one of these, and each is always Important:
- the tool could place, change or cancel an order, or call an endpoint that does;
- an API key, a real account id, a raw log or personal data could reach the repository, a log, a URL or another trader;
- a trader on the website could read or change another trader's data;
- the screen says something calmer than the recording: a rule break, a missing stop or missing prices not shown;
- a number (R, MAE, MFE, risk, net result) is wrong and not flagged `incomplete`.

How to review:
- A claim about behavior needs a file and a line as evidence; a claim about the firm's API needs a fixture or
  `docs/api-notes.md`.
- When a bug is one of a pattern, name every place.
- When the rebuild or the alerts change, check that a replay of the same log gives the same result as the live run,
  and the cases around New York midnight.
- When the session screen changes, check the same day on the check-out and in the day report: the counts must agree.
- When `docker/` or `server/` changes, the scripts must work with git older than 1.8.5 and bash older than 4.4.
- Check that the docs named in the diff say what the code does.
- Skip `python/src/blackbox/web/vendor/`, `docs/demo/`, `examples/sample/` and whatever CI checks.
- Style and naming are a Nit. Report five of those at most.
