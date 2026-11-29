# Pipeline hygiene

Approved design for two small fixes from issue #105 (review of PR #102). Both are in `muster/pipeline.py`.

## What to build

1. **Show a finding's verdict.** A reviewer's finding carries `verdict` (`confirmed` or `plausible`).
   `read_findings` keeps it, and nothing shows it: `_line` prints severity, where, summary and scenario. Change
   `_line` so the verdict follows the severity, as in `p1 confirmed muster/x.py:4: <summary> Scenario: <scenario>`.
   A finding with an empty verdict prints as it does today, with no doubled space. `_line` is the one place both
   the coder's fix brief (`quoted`) and the pull request comment (`comment`) take a finding's text from, so both
   show it.
2. **A git failure reading the lenses file is logged.** `review_lenses` returns None on any `core.CommandError`,
   which reads a broken repo or a failed git call as "the repo has no `docs/review-lenses.md`". Keep returning
   None (the run goes on with the default lenses), and keep a missing file silent, but when the failure is anything
   else write one line with `runs.log`, naming the card and the error. A missing file is the case where git's
   message says the path does not exist at that commit (git's wording: `does not exist in` or
   `exists on disk, but not in`).

## Rules

- No new module, setting or dependency. Tests go in the existing `tests/test_pipeline_text.py` (item 1) and
  `tests/test_pipeline_runs.py` (item 2), following the tests already there.
- Two tasks, in the order above, each `sonnet`.
- Each task's check is its own test file, for example
  `python -m pytest -q -p no:cacheprovider tests/test_pipeline_text.py`. The whole feature is checked with
  `python -m pytest -q -p no:cacheprovider tests/test_pipeline_text.py tests/test_pipeline_runs.py tests/test_pipeline_loop.py tests/test_pipeline_branch.py`.
