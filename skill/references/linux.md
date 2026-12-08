# Linux platform reference

## Managed profiles

The registry is `../browser-profiles.json`, beside the parent `SKILL.md`. It contains only `default` and agent-owned `profiles`; each profile has `label`, `description` and an absolute POSIX `user_data_dir` under `/var/lib/procvetaev-browser`.

Select a profile at task start, when the user requests a profile change, or when diagnosing a profile mismatch. Reuse that selection during subsequent browser operations in the same task:


1. Read and parse the sibling registry. Never infer profile IDs, labels or descriptions from the hostname, Hermes config, Chrome's `Default` directory or conversational memory.
2. If the user did not name a profile, select the registry `default` without asking. If the user named one, match `id`, `label` and `description`; require one unambiguous match. Zero or several matches require clarification and no browser mutation.
3. Determine the active profile with `/usr/local/libexec/procvetaev-browser-harness/browser-profile status`. Active state comes from the actual Chrome command line owning loopback CDP `9222`, not from the registry default.
4. If the selected profile is not active, run `/usr/local/libexec/procvetaev-browser-harness/browser-profile select <id>`. The helper exclusively owns systemd stop/start, port release, selected path and daemon reload. Never launch Chrome directly, edit `/run` state or call `systemctl` for profile switching.
5. Complete browser work through `browser_exec`. Never fall back to Browser Use, Computer Use/CUA, ordinary Chrome or an anonymous profile.

For an inventory request, read the sibling JSON and the helper status, show only registry profiles with ID/label/description plus default and active, and do not create or select anything.

Create a profile only after an explicit natural-language request. Generate an ASCII ID matching `[a-z0-9][a-z0-9-]{0,47}` and run:

```text
/usr/local/libexec/procvetaev-browser-harness/browser-profile create <id> --label <label> --description <description>
```

When the user assigns a clearer purpose to an existing profile, update only its metadata through `browser-profile update`; preserve its ID and `user_data_dir`. Change the default only after an explicit request through `browser-profile set-default <id>`. Never copy a user's personal Chrome profile or store credentials, ports or active state in the registry.

After profile creation, warn once that only one managed profile may be active and tasks requiring different profiles must not overlap. Different managed profiles cannot run simultaneously; same-profile tasks may run concurrently with separate Hermes task-owned daemons and tabs.

Targets persist across calls in the same Hermes task. The session-end hook closes only task-owned targets and their recursive popup descendants; unrelated concurrent-session and manual tabs remain untouched. Never perform global cleanup. If the process is killed before cleanup, leftover pages expire with the managed Chrome idle shutdown.

## Scheduling warning

When the user creates a scheduled task that explicitly uses the browser or names a managed profile, include one warning in the final response after creating it: only one managed profile can be active at a time, so scheduled tasks using different profiles must not overlap. Same-profile browser tasks may overlap in separate Hermes task-owned daemons and tabs. For unrelated scheduled tasks, omit browser-specific warnings. There is no automatic cross-profile queue.
