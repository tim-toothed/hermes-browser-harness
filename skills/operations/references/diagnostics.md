# Errors and recovery

## Website errors

Check whether the failure affects the task. Reload only read-only pages with no unsaved input. After a submission, check the exact record before continuing; never resubmit on error alone.

- 500/502/503/504 → Wait briefly, reload or reopen the section. Check for the expected data.
- 403 → Check the account, role and visible message. Reopen stale links from the site menu. For explicit permission denials, request access.
- 401 → Restore the intended session via SSO.
- 404 → Find the item from the current list.
- 429 → Respect Retry-After or back off.
- Automatic check or CAPTCHA → Wait briefly in the same tab. If safe, reload once and check for the expected content. If CAPTCHA persists or manual login is required, use [handoff](remote-access.md).

## Tool or CDP unavailable

Check whether the managed Chrome endpoint responds on loopback 9222. On Linux, inspect `/usr/local/libexec/hermes-browsered/browser-profile status`, `systemctl status hermes-chrome.service` and `journalctl -u hermes-chrome.service -n 50 --no-pager` through `terminal`. On Windows, inspect the managed Chrome process and configured profile, using the installed plugin's startup route. Reuse the bundled runtime rather than installing another CLI. Preserve other tasks when recovering shared Chrome.

## Missing or closed target

Inspect the task's remaining tabs and current URL. Continue on the surviving task-owned target, or create a replacement and navigate back to the required page. Check whether a popup closed normally. Avoid repeating a completed write merely because its original tab disappeared.

## Loading timeout or stale controls

Read current URL, document readiness and visible content. If the required control is still loading, wait for that specific element. If the page finished loading, inspect overlays, disabled state and current geometry. Refresh for an expired or broken page after checking whether an operation already completed. Reinspect controls after navigation.

## Human viewer failures

- Viewer disconnected → Check the share separately from browser automation.
- Windows: missing HTTPS origin or disabled viewer → Offer local control. If startup parked a tab, resume it by ID.
- Linux: broker unavailable or incomplete response → Check the listener and service error. Never substitute an unprotected URL.
- Revocation failed → Check that share's state before reporting closure.

## Verification

After recovery, check the last result first. Resume incomplete reads. Never replay a possibly dispatched write; reconcile the exact record read-only. Report the exact remaining obstacle if the available recovery path fails.
