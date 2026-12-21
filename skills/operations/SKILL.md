---
name: operations
description: Use for all browser interactions.
---

# Browsered

Use `browser_exec` for interactive pages and authenticated browser work. Use web/search tools for public discovery when interaction is unnecessary.

Before writing or scheduling a browser collector, load `browsered:scripting`. If the user requests browser collection, every scheduled run must use the Browsered SDK, even for public static HTML. Direct HTTP clients bypass the profile and site queue.

## Browser work

- For Enter-based search combine fill and `print(submit_search())` in one call. It presses Enter once and returns groups after content changes. Prefer `wait_for="CSS"` for a known new result. On timeout inspect the page before retrying. For rendered lists use `print(groups())` for repeated rows with titles, text, links and action IDs. Scope with `groups(selector='main',item='article',limit=5)` or use targeted JS if the inferred group is wrong. Both groups and snapshot replace previous IDs. For forms use `print(snapshot())` after readiness. Use exact numeric IDs from the latest snapshot on this document. For a save, send or other irreversible click use `print(submit_once(button_id))` after checking inputs. CSS or (x,y) also work. The default protects one logical submission per task across calls. Only for distinct authorized operations supply distinct stable operation= names, never a new key to retry. After blocked, timeout, lost response or uncertain result check read-only history/status for the exact record or receipt. Never substitute click, Enter, JS, refresh or another operation key. If still uncertain report it and stop. A single browser input cannot guarantee server deduplication. Use click(id) for navigation. Click once and observe in one call; `wait_for='CSS'` waits for a visible result, otherwise observation checks main text or link changes. A change or timeout does not establish a write: verify persisted state, never blindly resubmit. Refresh stale IDs with `snapshot(selector='main', limit=20, chars=600)`. On each detail read include the current URL in the same call as the visible name, brand and requested values, including follow-up reads.
- When asked to open a result, visit it and print its URL with the requested details. A link alone does not establish a visit. Keep writes scoped and verify the outcome before any retry.
- Site access queues automatically across tasks, including scheduled work. Verify the intended account before reading reports and immediately before committing. Stop on mismatch or ambiguity. On timeout check state before retrying; never bypass the queue.
- First navigation: use `goto_url(url)` in the task's isolated `about:blank` target; reserve `new_tab(url)` for an additional concurrent page.
- Hermes `task_id` owns daemon isolation and target persistence. `session` is an optional logical label, not a daemon/profile selector; reuse it when useful, never create a daemon per reasoning step.
- Keep the loaded page in that session and combine related inspection or extraction into as few calls as practical. Do not call `new_tab()` again when the task page already exists.
- Use `wait_for_load()` or targeted DOM/network conditions. Do not add fixed `time.sleep()` delays or polling loops.
- After the first unexpected click outcome, check for delayed success. Before retrying, visually inspect `print(inspect_click(x,y))` using viewport CSS coordinates, or `capture_screenshot()` for selector actions. The ring marks the requested point on the CURRENT page, not historical evidence. Compare the hit, overlay and intended control. Re-locate after layout changes. Never repeat a write whose outcome is unknown. Skip captures during sensitive entry.
- Stop for passwords, MFA/OTP or payment and follow Hermes security rules. Browsered disables `browser_vault`. Offer manual sign-in as described below. Existing SSO may be used. Never expose credentials, cookies or CDP WebSocket URLs.

## Working with pages

Before typing into a background tab, call `cdp("Emulation.setFocusEmulationEnabled", enabled=True)` so keyboard input reaches the page. For ordinary form fields use `fill_input` and verify the field value before submitting. If it differs, correct it before clicking Save. Never read back passwords or authentication codes.

Inspect the current URL and rendered state before acting. Prefer semantic DOM/accessibility data for controls; use screenshots for layout, canvas and visual errors. After a click or submission, inspect the resulting page or saved value before reporting success.

Use the existing target for navigation. Keep extra tabs only when the task needs concurrent pages; retain their IDs for switching. Downloads and upload paths belong to the browser host, which may be a remote Linux node. For visual forms start with `print(snapshot(visual=True))`. The right strip shows enlarged buttons with the actual click ID directly BELOW each crop. Read the icon first. Use `print(click(id))` for the icon, then choose the exact named menu item from `revealed` with `click(id)` BEFORE refreshing the snapshot. Do not click the opener again. For local files wait for `input[type=file]` after choosing the device source; never reuse old coordinates after layout changes. For native selects use `select_option(id, "visible label")`, never keyboard guesses or Enter. Combine known selections and fill in one call. Before submitting inspect the current visual snapshot, selectedOptions, editor text and attachment. For a pending downloadable result use `print(wait_for_download_control())` after the single submit; inspect the returned snapshot for the correct file. Do not guess a link selector or wait on an existing container. Never press Enter to troubleshoot a focused submit button. Never guess by order or probe by submitting. For a known filename in an empty dedicated folder use `print(download_file(download_button_id, absolute_file_path))` instead of clicking separately. Verify actual bytes before claiming success. Use the matching `drop_targets` CSS in `drop_file(css, absolute_path)` or inspect the labelled drop area first. Require the displayed filename before sending. Drag dispatch alone does not confirm acceptance. Use fill(id,text) for contenteditable. For canvas use snapshot(visual=True) and canvas_css to locate the icon in CSS pixels. For ordinary file inputs use `upload_file('input[type=file]', absolute_host_path)` and verify the selected filename and prompt before a single send. Wait for the final visible result, not a pending indicator; File System Access pickers are a separate API.

## Challenges and human interaction

Automatic checks (“Antibot Challenge Page”, “Проверяем браузер”) and a header-only page are transient. Stay on the same tab, call `wait_for_load(timeout=20)`, then `wait_for_element(selector, timeout=15, visible=True)` for actual results. Re-read the URL, title and visible text after waiting. If results appear, continue. A login button alone does not require login. Report a timeout as such; only call it a block if the page explicitly denies access. On a read-only public page with no unsaved state, if a puzzle appears, print the visible prompt and current URL, refresh the same page once, wait for content, and print the resulting page_info() and visible state. Never refresh a form, checkout or submission. If verification remains, stop for human handoff. Never solve a CAPTCHA or interact with a verification control.

For a challenge, inspect what the page actually requests. A normal refresh or retry is appropriate for a transient loading or expired-page error; check whether it changed the result and avoid repeating the same unsuccessful action. If the task remains blocked or requires the user's interaction, use [temporary browser control](references/remote-access.md) to hand over the same managed browser, then resume after the user finishes.

For direct Windows use (open the browser for me, leave this page open, I will work here myself), navigate only if requested, then `print(leave_open())` as the final action. This transfers the task tab without expiry. Stop automation and do not resume it. For normal research allow automatic cleanup. For temporary input followed by agent continuation use the sign-in flow instead.

For manual sign-in, follow [same-tab handoff](references/remote-access.md): `print(handoff_tab())` is the last browser action. On Windows default to direct local interaction. Only for explicit private owner link requests use `remote_handoff()` instead, following the reference. Never request credentials in chat. Pause automation, screenshots and page inspection during manual entry. After confirmation, revoke any link, use `resume_tab(handoff_id)` in the next task and verify sign-in without reading form values. Do not offer additional services.

Use the user's language. Describe the action, omit internal names and paraphrase errors.

## Managed profiles and platform details

`$HERMES_HOME/skills/browser-harness/browser-profiles.json` lists managed profiles. Use its default unless the user names another profile. Preserve existing logins and personal browser profiles.

Use the default profile automatically unless the user names one. Read [Profiles](references/profiles.md) for active-profile checks, switching and concurrency. Keep that selection for subsequent calls.

Read [Errors and recovery](references/diagnostics.md) when a tool or page fails. Read [Browser operations](references/browser-operations.md) for concrete interaction patterns.

Only one managed profile may be active at a time. Warn when scheduling overlapping tasks for different profiles. Same-profile tasks may use separate task-owned tabs.

## Human browser access

Read [Human browser access](references/remote-access.md) when the user requests browser viewing/control or a login requires human interaction. On Windows and Linux, deliver temporary access privately as one labeled Markdown link in the user's language. Never display a bare URL, domain or IP. Follow the reference for the code, expiry and revocation. Ordinary browser automation stays in `browser_exec`.

## Cookie banners (experimental)

Only when blocked by a cookie banner, probe with `autoconsent()`. If `detected` and refusal is authorized, `autoconsent(reject=True)` attempts one direct refusal. For `notice` only when authorized to acknowledge cookie notices, use `autoconsent(reject=True, acknowledge=True)` once. Prefer refusal; never acknowledge unrelated dialogs. After `dismissed` verify the intended control again. On uncertainty inspect without replay. Skip sign-in, challenges and checkout. Selected top-document selectors from DuckDuckGo Autoconsent 19.4.0 (browsered/autoconsent.js, MPL-2.0); no full engine or multistep flows.
