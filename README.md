# Browsered

![Browsered](banner.png)

Give Hermes Agent a persistent Google Chrome browser you can access remotely, even on a headless Linux server.

## Highlights

- **Hermes integration.** `browser_exec` launches the bundled `browsered` module in a separate process using the Hermes interpreter. Hermes resolves dependencies from `pyproject.toml`. Development and CI use `uv.lock`.
- **Google Chrome over CDP.** Persistent logins, browser settings, and your configured extensions.
- **Managed profiles.** Separate browser environments for different accounts.
- **Tab cleanup.** Close task-owned tabs and popups automatically while preserving unrelated tabs.
- **Remote access on Linux.** Open the agent’s browser through a temporary, OTP-protected HTTPS link.
- **On-demand lifecycle on Linux.** Start Chrome when needed and shut it down after inactivity.

## Installation

Requires an existing Hermes Agent installation. Install Browsered first; Remote Access is optional on Windows and Linux.

### Entry points

| File | Purpose |
|---|---|
| `install-browser-linux.sh` | Chrome, display environment and Browsered host integration on Debian/Ubuntu amd64 with systemd |
| `install-browser-windows.py` | Windows host integration with Chrome discovery and optional installation |
| `remote-access/install-remote-access.py` | Temporary OTP-protected browser access through our Browserface fork |
| `installer/lib.py` | Shared implementation used by the component installers; not an installation command |

Target: Hermes Agent >=0.23.0 on Windows or Linux. Stock 1.0.0 rejects the built-in tool name overrides during catalog validation. This checkout requires explicit override support and is not a catalog release.

Browsered executes Python on the host as the Hermes user. Enable it only for trusted users. It launches Chrome and a local daemon, checks processes and profile preferences, and uses loopback CDP. Chrome retains site sessions and downloads in its dedicated profile. Page content and screenshots may reach your model provider. The optional viewer grants control of the managed browser, including other tabs. Keep links private. No plugin telemetry is sent.

Host setup runs system commands, including package installation and Linux service configuration. Missing Chrome is downloaded from dl.google.com with a pinned SHA-256 (also Authenticode on Windows). When Google replaces the package, install Chrome manually and retry. Optional viewer setup verifies and extracts the bundled Browserface ZIP. CI rebuilds it from pinned source and compares the bytes. Browser commands require no separate uv installation.

`plugins.entries.browsered.settings` accepts `name` (fallback: `agent`), `executable`, `user_data_dir`, `profile_directory` (fallback: `Default`), `extensions` (list), and `remote_access` (object: `enabled`, `public_url`, `port`). Each supplied key replaces the corresponding `browser.harness` key as a whole. Leave installer-managed paths in `browser.harness` unless you also update the host launcher. `browser.cdp_url` stays shared with Hermes.

Run from a complete repository checkout. Component scripts import `installer/lib.py` and copy their adjacent payloads; downloading one script alone is insufficient.

### Migration from Browser Harness 1.5.1

Treat the plugin ID change as a replacement. Pause browser jobs, finish active tabs and back up configuration, the profile registry and the complete managed Chrome data directory with Chrome closed. Keep the old plugin for rollback. Install Browsered inactive, then run `hermes plugins disable browser-harness` before enabling Browsered. Update scheduled skill names and old plugin paths. Never run both providers together.

Windows: reuse the same Hermes home and `Hermes Automation` directory. Run host setup only after confirming the registry points there. Installer-owned legacy policy is archived under `backups/browsered`; review any custom policy manually. Restart the consumer after switching. Verify the selected account before resuming jobs. To roll back, disable Browsered, restore the archived policy and saved configuration, re-enable the previous plugin with its original permissions and restart the consumer.

Linux (experimental, stock 1.5.1 systemd host, /root/.hermes): run `bash install-browser-linux.sh --migration-plan` before switching. Inventory jobs, services, keyrings and proxy flags. Stop dispatch, exit viewer sessions, take a host snapshot and ensure free space for a full offline copy. Keep the gateway stopped until verification. Switch the plugin IDs as above, then run `bash install-browser-linux.sh --migrate` from the installed checkout. This disables the old timer and share broker, stops the legacy target, copies the service home to a new UID, rewrites registered paths, runs host setup and checks Chrome/CDP. Existing destinations, mixed paths and custom drop-ins require manual review. Verify each account before resuming; external keyrings can require sign-in. Reconfigure optional remote access separately.

During the same maintenance window `bash install-browser-linux.sh --rollback-migration` restores the saved registry, config and old service state and quarantines the copy. A failed apply attempts this automatically. Keep the old home intact. Inspect the journal under `backups` after interruption. Restore plugin selection separately (config snapshot is after plugin switch). Package changes, installed files, service accounts and new units are not uninstalled. Do not roll back over subsequent edits or active jobs. Pilot on a disposable systemd host before fleet use.

### Browsered

For a Git installation finish both steps below. Installing alone leaves the plugin inactive. Check `hermes plugins list --plain --no-bundled` for `enabled` and `browsered` before host setup. Run setup from the installed plugin directory, not another checkout.

```bash
hermes plugins install tim-toothed/hermes-browsered
hermes plugins enable browsered --allow-tool-override
```

The plugin registers `browsered:operations` and `browsered:scripting` directly with Hermes. No separate skill installation is required. Linux host setup stores the writable registry in `$HERMES_HOME/data/browsered/browser-profiles.json`. The old `skills/browser-harness/browser-profiles.json` remains readable before setup and on Windows.

### Linux host removal

Run `bash install-browser-linux.sh --uninstall-plan` as root to inspect the installed components, then `bash install-browser-linux.sh --uninstall` to stop and remove inventoried host files. The native Hermes plugin is managed separately. `/etc/hermes-browser/install.json` records installed file hashes, units and shared package versions. Changed payloads and untracked units require review. Chrome, profiles, shared packages, service accounts, proxy configuration and access secrets are retained. Run setup again to reinstall; repeat the optional remote stage if needed. Legacy migration moves recognized inactive service files and drop-ins into the rollback directory before host setup. Retain the backup until login and remote access are verified.

**Signing in from a messenger.** With tool overrides enabled Browsered disables `browser_vault` for the agent. Existing vault records are untouched. Never send passwords or verification codes in chat.

To sign in yourself, use the managed Chrome window locally or, if Remote Access is configured, request a temporary link in a private chat. Enter your credentials directly on the site. The agent pauses while you sign in and resumes after confirmation and link revocation. Manual sign-in does not require saving a login in Vault.

The commands above target the planned `hermes-browsered` repository after publication. Do not enable `browser-harness` and `browsered` together: both override `browser_exec`. The `browser.harness` settings and managed profile paths are retained for compatibility. To evaluate the work-in-progress `test` branch, use its complete checkout instead; do not assume the default plugin installation contains test-branch changes.

Linux:

```bash
cd ~/.hermes/plugins/browsered
sudo bash install-browser-linux.sh
```

Windows (PowerShell, from the plugin directory):

Run as your regular user. Setup checks standard Chrome paths and App Paths in the registry, verifies Google LLC Authenticode and reuses the installed browser with separate automation data. If missing on Windows x64, interactive setup offers the official system-wide Chrome MSI after terms acceptance. Only Windows Installer requests elevation. `--check-only` never installs Chrome. For unattended setup and other architectures, preinstall Chrome.

```powershell
python .\install-browser-windows.py
```

Add `--remote-access` to install Browserface (Node.js 20+, no npm required). Local automation does not require Node.js. Existing values survive reinstall. In Hermes `config.yaml`:

```yaml
browser:
  harness:
    remote_access:
      enabled: true
      public_url: ""
      port: 6080
```

Set `public_url` to a dedicated HTTPS origin before sharing. Set `enabled: false` to prevent new shares. Revoke active links separately.

Separately proxy the dedicated HTTPS origin (optional external port, no path) including `/ws` to `127.0.0.1:6080`, preserving Host, Origin and upgrades. Disable sensitive path logs. Never publish CDP. Share privately with the owner only: the viewer starts on the parked tab and can control other managed profile tabs. One link per port. `remote_handoff()` opens access for ten minutes. Use `revoke_remote(id)` before `resume_tab(id)` within fifteen minutes.

 Reload Hermes through its normal launcher, start a new chat and exercise `browser_exec` against `https://example.com`. Existing chats can retain the old tool set.

### Optional Remote Access on Linux

The installer requires root, `/root/.hermes`, the Browsered Chrome service and Python 3 with xz support. It uses `/usr/bin/node` (20+) or downloads a SHA-256-pinned private Node.js runtime on amd64 without replacing system Node.js. Configure an existing HTTPS reverse proxy for the broker and browser-view routes before external use. HTTPS/certificate provisioning is maintained separately from this repository.

```bash
sudo python3 remote-access/install-remote-access.py install --target-hostname "$(hostname)" --public-host YOUR_PUBLIC_IP_OR_DOMAIN --confirm-install
sudo python3 remote-access/install-remote-access.py check --target-hostname "$(hostname)" --public-host YOUR_PUBLIC_IP_OR_DOMAIN
```

A component check verifies local readiness. End-to-end acceptance requires opening the HTTPS link from another device, entering OTP, interacting with Chrome and revoking access.

### Current test-branch status

Remote Access installs a pinned build of [our Browserface fork](https://github.com/tim-toothed/browserface). Its Linux build has been exercised in a container; the full Linux HTTPS/OTP/viewer/revocation installation still needs a target-node run. The Windows native-dialog bridge is not a Linux accessibility bridge.

## Python scripts and no-agent cron

Use the Hermes interpreter and the active home with Browsered installed under `plugins/browsered`. Do not launch from the plugin source directory: the inner runtime has the same package name. Run trusted scripts only. Importing the SDK directly does not enforce plugin enablement; pause jobs before disabling or removing the plugin.

```python
import sys
from hermes_constants import get_hermes_home
sys.path.insert(0, str(get_hermes_home() / 'plugins'))
from browsered import Browser

with Browser(timeout_s=60) as browser:
    browser.goto_url('https://example.com/')
    browser.wait_for_element('h1', visible=True)
    print(browser.js('document.querySelector("h1").innerText'))
```

Each method runs through the managed tool adapter. JSON values cross the process boundary. Use `snapshot`, `fill`, `click` and `submit_once` with current references. Waiting for an absent element raises `TimeoutError`; browser failures raise `BrowserError`. Timeout is per call including site queue time. The scheduler has its own total deadline. A run owns its task until context exit or owner death. Never replay an uncertain write across jobs. For scheduling see [the scripting skill](skills/scripting/SKILL.md).

## Plugin lifecycle

Finish browser tasks and revoke temporary shares first. Run commands in the same Hermes profile. Restart any running gateway and use a fresh chat after each change.

### Update

For a branch-tracking Git install run `hermes plugins update browsered`. Review any new capability request. Check the installed revision with `git -C "<plugin-directory>" rev-parse HEAD`; the version string can stay unchanged. Verify the browser opens a page. Updating plugin files does not reinstall host services, Chrome or the viewer.

### Disable and resume

Run `hermes plugins disable browsered`. New processes no longer load `browsered:operations`; the built-in browser and Vault handlers return where available. To resume, run `hermes plugins enable browsered --allow-tool-override`. Disabling leaves the installed files and managed profile in place. It does not revoke a live viewer link or reset shared browser settings.

### Remove

Disable first, then run `hermes plugins remove browsered`. Check that the plugin directory is gone. The managed Chrome profile contains sensitive site sessions; keep it private and outside the plugin directory. The profile registry, `browser.harness`, shared CDP settings, caches, toolset preferences and separately installed host services are outside plugin removal. Review `browser.cdp_url` before using the built-in browser: it may still point at the same profile. Reinstall and explicitly grant overrides again to reuse Browsered.

## Remote access

Browsered automation and the human viewer use the same managed Chrome. The broker supplies temporary HTTPS links and OTP authentication; Browserface supplies the interactive page view. Credential intake and HTTPS provisioning are separate projects.

## Platform support

| Capability | Windows | Linux |
|---|---|---|
| Chrome through CDP | Yes | Yes |
| Persistent profiles and profile switching | Yes | Yes |
| Configured Chrome extensions | Yes | Yes |
| Task-owned tab cleanup | Yes | Yes |
| Temporary remote access | Opt-in | Yes |
| On-demand startup and idle shutdown | — | Yes |

## Limitations

- Only one managed profile can be active per node. Tasks requiring different profiles must not overlap.
- The Hermes Python environment needs `psutil` for managed listener verification. The plugin checks the listener PID, executable, debugging port, data root and profile directory before automation. The embedded runtime requires the verified endpoint supplied by the plugin. It does not discover, launch or update browsers independently.
- Tasks using the same profile have separate daemon and workspace keys derived from the full task ID and CDP endpoint. `BH_AGENT_WORKSPACE` selects the parent directory. Finish active tasks before upgrading; old workspace names are not migrated.
- Direct navigation, targeted attachment and timed handoff resumption wait for the site FIFO. On attached pages Browsered uses CDP Fetch for top-level documents. A redirect or page-driven navigation to a busy site is refused (`ERR_BLOCKED_BY_CLIENT`) before the destination request. Inspect the result; never replay a pending write. Do not override Fetch interception on managed sessions.
- This coordinates managed actions, not every network request. Subresources, embedded frames, unattended popups, detached tabs, raw target creation with a URL and manual browsing are outside the document gate. Prefer `new_tab(url)` to attach before navigating.
- After an execution timeout, daemon liveness does not establish the result of an action. SDK exit reports cleanup failures and removes empty run directories. Files and submission markers are preserved. Default screenshots and overlays get unique names in the task workspace; callers own explicit paths. On daemon exit, Browsered keeps the latest 20 completed managed task logs, skipping active or locked files.
- The default Linux idle timeout is 60 minutes.
- Extensions are user-configured; none are bundled.

## Roadmap

Planned improvements; availability and scope may change.

- **Linux Browserface acceptance.** Exercise the full installation, OTP access and revocation path on a target node.
- **CAPTCHA and antibot workflows.** Evaluate supported automation, instruction-related limitations, and clear handoff to a human when manual verification is required.
- **Concurrent profiles.** Support multiple active browser profiles with memory-aware scheduling and account isolation, including on resource-constrained Linux hosts.
- **Windows access tools.** Bring Secret Intake to Windows.
- ~~**Unambiguous version identification.** Show the Browsered version in agent-facing descriptions and skills without mixing it with the bundled dependency's version.~~

## Credits and license

Uses Browser Use’s Browser Harness runtime, distributed under its upstream MIT license.

Hermes integration and host orchestration are MIT licensed. Third-party data and adapters retain their terms: [Public Suffix List](https://publicsuffix.org/list/) and `browsered/autoconsent.js` (MPL-2.0, see `browsered/autoconsent.LICENSE`), and the filtered [AdGuard Cookie Notices](https://github.com/AdguardTeam/AdguardFilters) index ([GPL-3.0](https://www.gnu.org/licenses/gpl-3.0.html), generated by `ci/update_cookie_index.py`).

The bundled browser implementation includes code from Browser Use Browser Harness, licensed under MIT:

```text
MIT License

Copyright (c) 2026 Browser Use

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Cookie banners (experimental)

Only when blocked by a cookie banner, probe with `autoconsent()`. If `detected` and refusal is authorized, `autoconsent(reject=True)` attempts one direct refusal. For `notice` only when authorized to acknowledge cookie notices, use `autoconsent(reject=True, acknowledge=True)` once. Prefer refusal; never acknowledge unrelated dialogs. After `dismissed` verify the intended control again. On uncertainty inspect without replay. Skip sign-in, challenges and checkout. Selected top-document selectors from DuckDuckGo Autoconsent 19.4.0 (browsered/autoconsent.js, MPL-2.0); no full engine or multistep flows. The offline AdGuard Cookie Notices index (GPL-3.0, https://filters.adtidy.org/extension/chromium/filters/18.txt) supplies domain-specific CSS lookups only. Refresh with `python ci/update_cookie_index.py`.
