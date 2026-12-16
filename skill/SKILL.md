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

## Working with pages

Inspect the current URL and rendered state before acting. Prefer semantic DOM/accessibility data for controls; use screenshots for layout, canvas and visual errors. After a click or submission, inspect the resulting page or saved value before reporting success.

Use the existing target for navigation. Keep extra tabs only when the task needs concurrent pages; retain their IDs for switching. Downloads and upload paths belong to the browser host, which may be a remote Linux node. For ordinary file inputs, use CDP DOM.setFileInputFiles with an absolute host path; File System Access pickers are a separate API.

## Challenges and human interaction

For a challenge, inspect what the page actually requests. A normal refresh or retry is appropriate for a transient loading or expired-page error; check whether it changed the result and avoid repeating the same unsuccessful action. If the task remains blocked or requires the user's interaction, use [Remote Access](references/remote-access.md) to hand over the same managed browser, then resume after the user finishes.

Browser Harness disables `browser_vault` for this profile. Use Remote Access when configured, otherwise ask the user to sign in locally in managed Chrome if available. If neither route exists, report the blocker. Verify the intended account after sign-in. A session does not imply a saved password. Secret Intake is optional for separately requested secret storage; never request secrets in chat.

## Managed profiles and platform details

The sibling `browser-profiles.json` lists managed profiles. Use its default unless the user names another profile. Preserve existing logins and personal browser profiles.

Before first navigation, select the registry default or the user's named profile. Read [Profiles](references/profiles.md) for active-profile checks, switching and concurrency. Keep that selection for subsequent calls.

Read [Errors and recovery](references/diagnostics.md) when a tool or page fails. Read [Browser operations](references/browser-operations.md) for concrete interaction patterns.

Only one managed profile may be active at a time. Warn when scheduling overlapping tasks for different profiles. Same-profile tasks may use separate task-owned tabs.

## Human browser access

Read [Human browser access](references/remote-access.md) when the user requests browser viewing/control or a login requires human interaction. The reference covers temporary links, OTP and revocation. Ordinary browser automation stays in `browser_exec`.
