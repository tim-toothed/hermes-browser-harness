# Windows platform reference

## Managed Profile Contract

The registry is `../browser-profiles.json`, beside the parent `SKILL.md`. Select its `default` entry unless the user explicitly identifies another profile.

Rules:

1. Every `user_data_dir` must be an absolute path to a separate agent-owned directory. Never point at, copy, reset, inspect, or delete a user's personal Chrome profile.
2. Only one managed Chrome profile may own `127.0.0.1:9222` at a time. Hermes `task_id` owns daemon isolation and task targets; a model-provided session label does not select or isolate Chrome profiles.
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

When the user creates a scheduled browser task for a named profile, warn once that tasks requiring different profiles must not overlap. Same-profile tasks may use separate Browser Harness sessions.

## Diagnostics

- If `browser_exec` cannot connect, verify the configured endpoint, the Chrome process command line, and the selected `user_data_dir`; then inspect the plugin/runtime error.
- Do not install a separate `browser-harness` executable to mask a bundled-runtime error.
