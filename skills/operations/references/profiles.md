# Profiles, concurrency and scheduling

Select the registry default unless the user names a profile. Reuse the selection throughout the task. On Linux prefer `$HERMES_HOME/data/browsered/browser-profiles.json` when present. Otherwise (including Windows) use `$HERMES_HOME/skills/browser-harness/browser-profiles.json`. Match requested IDs, labels and descriptions; clarify ambiguous matches.

Pass `profile_id` on every `browser_exec` call after choosing a registered profile, including when a registry default differs from the original installer profile. This checks the selected profile; it does not switch Chrome. If ownership verification fails, stop and check the active process, registry and selected profile before proceeding.

## Concurrency and scheduling

Only one profile owns port 9222 at a time. Same-profile tasks may run concurrently in task-owned tabs. Different profiles need separate time windows; there is no automatic cross-profile queue. Before switching profiles, account for other ongoing browser tasks and human access; a switch restarts their shared browser. Warn about this limitation when creating an additional profile or an explicitly browser-based scheduled task. A status response identifies the active profile, not whether all browser tasks have finished.

## Linux operations

3. Determine the active profile with `/usr/local/libexec/hermes-browsered/browser-profile status`. Active state comes from the actual Chrome command line owning loopback CDP `9222`, not from the registry default.
4. If the selected profile is not active, run `/usr/local/libexec/hermes-browsered/browser-profile select <id>`. The helper exclusively owns systemd stop/start, port release, selected path and daemon reload. Never launch Chrome directly, edit `/run` state or call `systemctl` for profile switching.
5. Complete browser work through `browser_exec`. Never fall back to Browser Use, Computer Use/CUA, ordinary Chrome or an anonymous profile.

For an inventory request, read the selected registry and the helper status, show only registry profiles with ID/label/description plus default and active, and do not create or select anything.

Create a profile only after an explicit natural-language request. Generate an ASCII ID matching `[a-z0-9][a-z0-9-]{0,47}` and run:

```text
/usr/local/libexec/hermes-browsered/browser-profile create <id> --label <label> --description <description>
```

When the user assigns a clearer purpose to an existing profile, update only its metadata through `/usr/local/libexec/hermes-browsered/browser-profile update <id> --label <label> --description <description>`; preserve its ID and `user_data_dir`. Change the default only after an explicit request through `/usr/local/libexec/hermes-browsered/browser-profile set-default <id>`. Never copy a user's personal Chrome profile or store credentials, ports or active state in the registry.

After profile creation, warn once that only one managed profile may be active and tasks requiring different profiles must not overlap. Different managed profiles cannot run simultaneously; same-profile tasks may run concurrently with separate Hermes task-owned daemons and tabs.

Targets persist across calls in the same Hermes task. The session-end hook closes only task-owned targets and their recursive popup descendants; unrelated concurrent-session and manual tabs remain untouched. Never perform global cleanup. If the process is killed before cleanup, leftover pages expire with the managed Chrome idle shutdown.


## Windows operations

3. For the selected default profile, call `browser_exec` directly. Plugin code owns endpoint reuse and cold startup using the configured executable, profile, and loopback CDP endpoint; do not run a terminal profile-status preflight for every page operation.
4. Use terminal owner/process verification only for an explicit non-default profile switch or when diagnosing a profile/endpoint mismatch.
5. If another registered profile is active, close it through CDP, verify its exact process tree exited and port `9222` became free, then launch the selected registered profile with:
   - `--remote-debugging-address=127.0.0.1`
   - `--remote-debugging-port=9222`
   - its registered `--user-data-dir`
   - configured `--profile-directory` for that managed profile root
   - `--disable-background-mode`
   - `--no-first-run`
   - `--no-default-browser-check`
   - `--start-minimized`
6. Never terminate unrelated `chrome.exe` processes.
7. Create or change profiles only on an explicit user request. Preserve existing registry entries and change `default` only when explicitly requested.
8. Write the registry atomically with Python JSON parsing and `os.replace`; never edit it with string replacement.

