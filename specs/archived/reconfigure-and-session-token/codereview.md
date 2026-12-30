# Tasks: Code review — main

**Branch**: main **Context**: spec.md **Target**: uncommitted and untracked changes, 11 files **Base**: origin/main @ a8d3274 **Head**: a8d3274 plus working tree **Reviewed**: 2026-12-30 **Status**: Done ✅

## Summary

Verdict: ship after fixes. The change does what was asked: reconfigure, and an optional session token in setup, reconfigure and reauthentication. No Critical or High finding. The work left is test coverage, one consistency gap in the token path and small text items.

| Severity | Count |
|---|---|
| Critical | 0 |
| High | 0 |
| Medium | 4 |
| Low | 7 |
| Info | 5 |

Requirement fit:

| Criterion | Status | file:line |
|---|---|---|
| Change e-mail and password of an existing entry, entities and options kept | Met | custom_components/intelbras_allo/config_flow.py:267-319 |
| Optional session in setup, reconfigure and reauthentication | Met | custom_components/intelbras_allo/config_flow.py:321-357 |
| Refuse a session that cannot read the doorbell | Met | custom_components/intelbras_allo/config_flow.py:237-248 |
| Secrets never prefilled or logged | Met | custom_components/intelbras_allo/config_flow.py:312-317 |
| Secrets never sent outside cloudedge360.com or the saved host | Partial (see Needs Verification) | custom_components/intelbras_allo/api.py:258 |
| Version, docs, translations, tests | Met | custom_components/intelbras_allo/manifest.json:12 |

Units or checks that could not be completed: the reviewers could not run tests (no Python on the review machine).

## Phase 1: Low and conventions ✅

- [x] T001 [Low] Probe a typed token on reconfigure and reauthentication too, in custom_components/intelbras_allo/config_flow.py.
  - Problem: only setup probes the token with the push settings call.
  - Why (trace): the update path lists devices and reads the shadow, neither of which proves that the user ID works for the push channel.
  - Fix direction: call `_async_check_token` for every token submit, before discovery or update.
  - Verify: a reconfigure test where the probe fails leaves the entry unchanged.
- [x] T002 [P] [Low] Use "campainha" in the new pt-BR config strings, in custom_components/intelbras_allo/translations/pt-BR.json.
  - Problem: the new strings say "interfone" while the same flow says "campainha".
  - Why (trace): the user sees both names in one flow.
  - Fix direction: change the reconfigure description and the wrong_account error.
  - Verify: no "interfone" left under "config".
- [x] T003 [P] [Low] Make TestCloudErrors an IsolatedAsyncioTestCase, in tests/test_api.py.
  - Problem: the new class runs async code with asyncio.run.
  - Why (trace): AGENTS.md says async tests use IsolatedAsyncioTestCase.
  - Fix direction: async test methods that await the client.
  - Verify: the four tests pass.

**Checkpoint**: ✋ Run the related tests.

## Phase 2: Tests and docs ✅

- [x] T004 [Medium] Add host allow-list cases in tests/test_config_flow.py.
  - Problem: look-alike domains and the saved-host exception are untested.
  - Why (trace): weakening the suffix or removing the exception keeps every test green.
  - Fix direction: reject `evilcloudedge360.com`, `cloudedge360.com.evil.example` and `cloudedge360.com`; accept a saved host outside the suffix on reconfigure.
  - Verify: each mutation makes a test fail.
- [x] T005 [Medium] Test the prefill of the password form in tests/test_config_flow.py.
  - Problem: nothing checks that the password is never suggested.
  - Why (trace): after a failed submit the raw input holds the password.
  - Fix direction: assert the suggestions are exactly e-mail, country and phone code, before and after a failed submit.
  - Verify: adding the password key to the suggestions makes a test fail.
- [x] T006 [Medium] Submit a password reauthentication of a token entry in tests/test_config_flow.py.
  - Problem: the form is only opened.
  - Why (trace): this is the path that broke for entries without e-mail.
  - Fix direction: submit and assert the data passed to the update.
  - Verify: the test passes.
- [x] T007 [Medium] Test the failures of the password path in tests/test_config_flow.py.
  - Problem: rejected login, unreachable cloud and a rejected device read are untested.
  - Why (trace): a wrong password is the most common failure.
  - Fix direction: assert `invalid_auth`, `cannot_connect` and that the entry is not updated.
  - Verify: the tests pass.
- [x] T008 [Low] Test the remaining token and discovery branches in tests/test_config_flow.py.
  - Problem: probe network error, several devices and no device are untested.
  - Why (trace): the discovery code was moved by this change.
  - Fix direction: one case each.
  - Verify: the tests pass.
- [x] T009 [Low] Test host normalisation and value checks in tests/test_config_flow.py.
  - Problem: every test input is already clean.
  - Why (trace): removing the normalisation keeps the tests green.
  - Fix direction: padded token, host with upper case, scheme and slash; non-ASCII and control characters.
  - Verify: the tests pass.
- [x] T010 [P] [Low] Say which servers are accepted, in README.md.
  - Problem: the user docs do not mention the restriction behind `invalid_host`.
  - Why (trace): the user meets the error with no explanation.
  - Fix direction: one sentence in the session token section.
  - Verify: read the section.

**Checkpoint**: ✋ Run the whole suite, which takes a few seconds.

## Needs Verification

- Password sign-in posts the encrypted password to the host named by the vendor region lookup without the suffix check (api.py:258). Not changed: the host comes from the vendor over HTTPS, not from the user, this predates the change, and restricting it could break a region whose server uses another domain.
- Signed calls follow redirects and carry the token in custom headers (api.py:536). No redirect by the cloud is known.
- The shadow read sends the token in the query string (api.py:530). Predates this change; whether the cloud accepts the call without it is unknown.
- Whether the cloud refuses the shadow read of another account's doorbell (config_flow.py:239). Needs a second account.

## Diagnostics Coverage

| Source | Status (ran, failed or skipped) | Notes |
|---|---|---|
| SonarLint | ran | 0 findings in the four JSON files; it has no Python support. |
| TypeScript | ran | Not applicable to Python. |
| IntelliJ | skipped | No IDE tool available to the reviewers. |

Files not covered by any source: api.py, config_flow.py, tests/test_api.py, tests/test_config_flow.py.

## Not Flagged

- Typed server validation rejects `/`, `@`, `:`, `?`, `#`, spaces, trailing dot and the bare domain.
- Typed user ID and token cannot inject headers.
- Entry data is replaced, so a token session drops e-mail and codes, and nothing else reads them.
- Performance: flow requests are bounded by a timeout and one reload happens per reconfigure.
- README says only the token is kept, while the entry also keeps identifiers and e-mail (predates this change).
- Decision records for this change are written by the finalize step.

## Dependencies & Execution Order

- T004 to T009 depend on T001, which changes the token path under test.

## Progress Tracking

| Phase | Tasks | Done |
|---|---|---|
| 1: Low and conventions | 3 | 3 |
| 2: Tests and docs | 7 | 7 |
| Total | 10 | 10 |

---

_Generated by /ks-codereview. All tasks implemented on 2026-12-30; 147 tests pass._
