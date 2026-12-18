# Browsered CI

On pushes and PRs targeting `test`, `plugin-lifecycle` exercises stock Hermes
0.23.0 and 1.0.0 on Windows and Ubuntu. It installs HEAD^ from a temporary Git remote,
enables overrides, advances the remote to HEAD and checks the installed SHA.
Fresh processes check tool ownership and skill visibility after every command,
including disable, re-enable and removal. Reproduce with `python ci/lifecycle.py`
in the pinned Hermes environment with a full plugin checkout and HERMES_HOME
and HERMES_REAL_HOME pointing to the same new path inside an empty temporary
directory. Headless Chrome signs in once on loopback. Fresh processes must retain the session, registry and configured profile after update and removal.

Run `python ci/smoke.py` in a Hermes Python environment with Chrome available and `HERMES_ALLOW_PRIVATE_URLS=true` scoped to this disposable test process. For a minimal host use Python 3.13, install `ci/requirements.txt`, and set PYTHONPATH to the Hermes checkout pinned in `.github/workflows/browser-ci.yml`. Use disposable runners only. Linux needs a writable /run/hermes-browser and google-chrome. Windows uses the default Chrome installation or CHROME_PATH. Each run creates a temporary Hermes home, port and Chrome data directory. Windows exercises cold launch; Linux supplies a headless browser (no systemd). The handler and session-end hook are invoked directly, not via plugin discovery. Timings are diagnostic only.

The deterministic order case uses CDP focus emulation for background typing. It verifies the saved form, one POST, and the untouched neighbouring order. It does not cover default background focus.

## Local agent evaluation (Windows only)

`python ci/local_eval.py studio` runs a loopback-only icon workflow with a vision-capable model. It enables image input only for the disposable Studio profile. Randomly positioned raster buttons open a file field, submit, or cancel. The server checks the uploaded text, prompt and click order and returns a delayed line count and random receipt. A screenshot call alone cannot prove visual reasoning. No Google account or external upload is needed; the model provider receives the test page and screenshots.

`studio-menu` and `studio-canvas` add a trusted editor input, Pro/16:9 settings, a delayed receipt and byte comparison of the downloaded result. Set `STUDIO_SMOKE=1` for the deterministic Chrome smoke: it knows the icon layout and tests mechanics only. Run each mode separately via `ci/local_eval.py` to evaluate model decisions.

`python ci/local_eval.py manual` checks a Windows request to leave a page open for personal use. The final tool result must identify the surviving page at the requested URL. The Windows lifecycle smoke also checks final-page replacement and permanent release across session cleanup. Temporary sign-in handoffs retain their expiry and single-use resume token.

`python ci/local_eval.py lost` commits a request, truncates its response and checks a single POST plus the exact receipt read from history. Smoke also drops the connection before headers: count transport retries separately from unique client requests, with server deduplication in that variant only.

`submit_once(target, operation='submit')` accepts a snapshot ID, unique CSS or CSS pixel pair. It reserves a hashed operation marker before input in the task workspace. Reuse the same operation across calls. A blocked or uncertain dispatch needs read-only reconciliation; never change keys to retry. New tasks, deleted workspaces, ordinary click/keyboard/JS and network retries are outside the guard. Exactly-once effects require site-side idempotency.

`python ci/local_eval.py account` checks receipt retrieval without account hints. Smoke checks automatic FIFO across four tasks sharing localStorage, parallel access to a different host and refusal of a circular wait. All explicit HTTP(S) navigations (including public pages) queue by browser and registrable domain using the bundled Mozilla Public Suffix List (MPL-2.0, source and revision in browsered/public_suffix_list.txt). Task daemons hold admission until exit. Waiting consumes the outer tool timeout. Dead callers are pruned on contention. A cycle requires ending a task. This coordinates cooperating Browsered tasks sharing the runtime path, not other clients. Redirects and script-driven transitions can reach the network before the new page is observed. Separate registrable domains may share a login. Check the actual account before using data or submitting.

`ci/smoke.py` also exercises SDK calls, forced owner and waiter termination, exception cleanup and a disposable no-agent run through `cron.scheduler.run_job`. No schedule or delivery is created. `python ci/local_eval.py scripting` separately checks autonomous skill selection and generated script syntax; generated code is not executed. To measure only the SDK facade use `python -m coverage run --branch --include="*/sdk.py" ci/smoke.py` and `python -m coverage report -m` in the smoke environment.

Warm by default: a separate read-only turn primes the same CLI and Chrome. Compare `task` in `setup/task/exit`, excluding setup and shutdown. The browser endpoint must survive the measured turn. Append `--cold` after the case (e.g. `orders --cold`) for a fresh run; first tool latency includes navigation and is not pure Chrome startup.

For guest browsing run `python ci/local_eval.py ozon`, `wb` or `instagram`.
Fresh Chrome profiles only. Keep terminal in the Hermes toolsets: without it
Hermes omits browser_exec. Actual terminal calls fail the routing check.
Inspect observed snippets and final answers manually: matching links and text
are evidence filters, not proof of the item, volume, price tier or caption.
Record login walls and challenges separately from model failures. Never
commit raw session traces. No live sites run in Actions.

Run `python ci/local_eval.py` with the installed Hermes interpreter on a trusted disposable desktop. Requires a configured Chat Completions provider (`EVAL_PROVIDER`, default `cliproxy-d1`) and its key_env available in the active Hermes secret scope. The test copies the candidate plugin with its native `browsered:operations` skill to a temporary home and calls `HermesCLI.chat` in normal mode (no `-q` or `--oneshot`) with gpt-5.6-luna, low, fourteen turns and a 165s budget. This is profile isolation, not a sandbox: terminal and browser code can access the host. Never run untrusted revisions. No provider key is needed in Actions.

Fixed task: save the draft note for order 1042 once without editing 1041. The agent receives the URL and business task only. Inspect the JSON checks and actual tool order; a missing successful skill_view before browser_exec fails the explicit-load criterion. A redirect GET establishes server readback, not that the model inspected the result. The answer check matches fields only. An unsuccessful exit fails the evaluation. Compare repeated independent trials including failures, keeping model, Hermes revision, plugin, skill and task constant. Do not retry until green.
