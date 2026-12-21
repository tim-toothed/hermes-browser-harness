# Errors and recovery

## Challenges

Automatic checks (“Antibot Challenge Page”, “Проверяем браузер”) and a header-only page are transient. Stay on the same tab, call `wait_for_load(timeout=20)`, then `wait_for_element(selector, timeout=15, visible=True)` for actual results. Re-read the URL, title and visible text after waiting. If results appear, continue. A login button alone does not require login. Report a timeout as such; only call it a block if the page explicitly denies access. On a read-only public page with no unsaved state, if a puzzle appears, print the visible prompt and current URL, refresh the same page once, wait for content, and print the resulting page_info() and visible state. Never refresh a form, checkout or submission. If verification remains, stop for human handoff. Never solve a CAPTCHA or interact with a verification control.

For a challenge, inspect what the page actually requests. A normal refresh or retry is appropriate for a transient loading or expired-page error; check whether it changed the result and avoid repeating the same unsuccessful action. If the task remains blocked or requires the user's interaction, use [temporary browser control](remote-access.md) to hand over the same managed browser, then resume after the user finishes.

Start with the exact failing operation and its result. Separate a transport failure from a page's own error. Check the current target before repeating an action; a timed-out submission may already have succeeded.

## Tool or CDP unavailable

Check whether the managed Chrome endpoint responds on loopback 9222. On Linux, inspect `/usr/local/libexec/hermes-browsered/browser-profile status`, `systemctl status hermes-chrome.service` and `journalctl -u hermes-chrome.service -n 50 --no-pager` through `terminal`. On Windows, inspect the managed Chrome process and configured profile, using the installed plugin's startup route. Reuse the bundled runtime rather than installing another CLI. Preserve other tasks when recovering shared Chrome.

## Missing or closed target

Inspect the task's remaining tabs and current URL. Continue on the surviving task-owned target, or create a replacement and navigate back to the required page. Check whether a popup closed normally. Avoid repeating a completed write merely because its original tab disappeared.

## Loading timeout or stale controls

Read current URL, document readiness and visible content. If the required control is still loading, wait for that specific element. If the page finished loading, inspect overlays, disabled state and current geometry. Refresh for an expired or broken page after checking whether an operation already completed. Reinspect controls after navigation.

## Website errors and challenges

Read the actual error: authorization, rate limit, network failure and validation need different responses. Check existing login and the intended account. Refresh only a recoverable read-only page without unsaved input, at most once for a transient challenge. For a challenge or login that remains blocked, follow [temporary browser control](remote-access.md) and resume after human interaction. Repeating the same failed step without a changed condition adds no evidence.

## Human viewer failures

Browserface is only the human-view transport; its disconnection does not establish that browser_exec failed. For link expiry, OTP rejection, viewer HTTP/WebSocket failures and revocation, read remote-access.md. Keep automation and human-access recovery scoped to the failing component.

## Verification

After recovery, check the last result first. Resume incomplete reads. Never replay a possibly dispatched write; reconcile the exact record read-only. Report the exact remaining obstacle if the available recovery path fails.
