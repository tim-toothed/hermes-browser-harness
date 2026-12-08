---
name: browser-harness
description: Automate managed Chrome with browser_exec.
---

# Browser Harness

Use `browser_exec` for interactive pages and authenticated browser work. Use web/search tools for public discovery when interaction is unnecessary.

## Browser work

- First navigation: use `goto_url(url)` in the task's isolated `about:blank` target; reserve `new_tab(url)` for an additional concurrent page.
- Hermes `task_id` owns daemon isolation and target persistence. `session` is an optional logical label, not a daemon/profile selector; reuse it when useful, never create a daemon per reasoning step.
- Keep the loaded page in that session and combine related inspection or extraction into as few calls as practical. Do not call `new_tab()` again when the task page already exists.
- Use `wait_for_load()` or targeted DOM/network conditions. Do not add fixed `time.sleep()` delays or polling loops.
- Use accessibility/CDP inspection first; use screenshots when visual state matters.
- Stop for passwords, MFA/OTP or payment and follow the host secure-input workflow. Existing SSO may be used. Never expose credentials, cookies or CDP WebSocket URLs.

## Managed profiles and platform details

The sibling `browser-profiles.json` lists managed profiles. Use its default unless the user names another profile. Preserve existing logins and personal browser profiles.

Read only the reference matching the host for profile operations and connection diagnostics:

- [Linux](references/linux.md).
- [Windows](references/windows.md).

Only one managed profile may be active at a time. Warn when scheduling overlapping tasks for different profiles. Same-profile tasks may use separate task-owned tabs.

## Human browser access

Read [Human browser access](references/human-access.md) when the user requests browser viewing/control or a login requires human interaction. The reference covers temporary links, OTP and revocation. Ordinary browser automation stays in `browser_exec`.
