# Hermes Browser Harness

![Hermes Browser Harness](banner.png)

Give Hermes Agent a persistent Google Chrome browser you can access remotely, even on a headless Linux server.

## Highlights

- **Hermes integration.** A single `browser_exec` tool with a bundled, version-locked Browser Harness runtime.
- **Google Chrome over CDP.** Persistent logins, browser settings, and your configured extensions.
- **Managed profiles.** Separate browser environments for different accounts.
- **Tab cleanup.** Close task-owned tabs and popups automatically while preserving unrelated tabs.
- **Remote access on Linux.** Open the agent’s browser through a temporary, OTP-protected HTTPS link.
- **On-demand lifecycle on Linux.** Start Chrome when needed and shut it down after inactivity.

## Installation

Requires an existing Hermes Agent installation. Install Browser Harness first; Remote Access is an optional Linux component.

### Entry points

| File | Purpose |
|---|---|
| `install-browser-linux.sh` | Chrome, display environment and Browser Harness host integration on Debian/Ubuntu amd64 with systemd |
| `install-browser-windows.py` | Browser Harness host integration using installed Google Chrome on Windows |
| `remote-access/install-remote-access.py` | Temporary OTP-protected browser access through our Browserface fork |
| `installer/lib.py` | Shared implementation used by the component installers; not an installation command |

Run from a complete repository checkout. Component scripts import `installer/lib.py` and copy their adjacent payloads; downloading one script alone is insufficient.

### Browser Harness

```bash
hermes plugins install tim-toothed/hermes-browser-harness
hermes plugins enable browser-harness --allow-tool-override
```

While enabled, Browser Harness hides the Hermes `browser_vault` tool across the profile, including preview. Stored entries are untouched. Use existing sessions or sign in manually via Remote Access or local managed Chrome. Disable the plugin and restart Hermes to restore stock tools on an unpatched host.

These commands use the default repository branch. To evaluate the work-in-progress `test` branch, use its complete checkout instead; do not assume the default plugin installation contains test-branch changes.

Linux:

```bash
cd ~/.hermes/plugins/browser-harness
sudo bash install-browser-linux.sh
```

Windows (PowerShell):

```powershell
cd "$env:LOCALAPPDATA\hermes\pluginsrowser-harness"
& "$env:LOCALAPPDATA\hermes\hermes-agent
env\Scripts\python.exe" .\install-browser-windows.py
```

The host installer does not install optional web components. Reload Hermes through its normal launcher, start a new chat and exercise `browser_exec` against `https://example.com`. Existing chats can retain the old tool set.

### Optional Remote Access on Linux

The installer requires root, `/root/.hermes`, the Browser Harness Chrome service and Node.js 20 or newer. Configure an existing HTTPS reverse proxy for the broker and browser-view routes before external use. HTTPS/certificate provisioning is maintained separately from this repository.

```bash
sudo python3 remote-access/install-remote-access.py install --target-hostname "$(hostname)" --public-host YOUR_PUBLIC_IP_OR_DOMAIN --confirm-install
sudo python3 remote-access/install-remote-access.py check --target-hostname "$(hostname)" --public-host YOUR_PUBLIC_IP_OR_DOMAIN
```

A component check verifies local readiness. End-to-end acceptance requires opening the HTTPS link from another device, entering OTP, interacting with Chrome and revoking access.

### Current test-branch status

Remote Access installs a pinned build of [our Browserface fork](https://github.com/tim-toothed/browserface). Its Linux build has been exercised in a container; the full Linux HTTPS/OTP/viewer/revocation installation still needs a target-node run. The Windows native-dialog bridge is not a Linux accessibility bridge.

## Remote access

Browser Harness automation and the human viewer use the same managed Chrome. The broker supplies temporary HTTPS links and OTP authentication; Browserface supplies the interactive page view. Credential intake and HTTPS provisioning are separate projects.

## Platform support

| Capability | Windows | Linux |
|---|---|---|
| Chrome through CDP | Yes | Yes |
| Persistent profiles and profile switching | Yes | Yes |
| Configured Chrome extensions | Yes | Yes |
| Task-owned tab cleanup | Yes | Yes |
| Temporary remote access | — | Yes |
| On-demand startup and idle shutdown | — | Yes |

## Limitations

- Only one managed profile can be active per node. Tasks requiring different profiles must not overlap.
- Tasks using the same profile can run in separate session/tab namespaces.
- The default Linux idle timeout is 60 minutes.
- Extensions are user-configured; none are bundled.

## Roadmap

Planned improvements; availability and scope may change.

- **Linux Browserface acceptance.** Exercise the full installation, OTP access and revocation path on a target node.
- **CAPTCHA and antibot workflows.** Evaluate supported automation, instruction-related limitations, and clear handoff to a human when manual verification is required.
- **Concurrent profiles.** Support multiple active browser profiles with memory-aware scheduling and account isolation, including on resource-constrained Linux hosts.
- **Windows access tools.** Bring Secret Intake and temporary, OTP-protected Remote Access to Windows, using the planned Browserface integration.
- ~~**Unambiguous version identification.** Show the Hermes Browser Harness version in agent-facing descriptions and skills without mixing it with the bundled dependency's version.~~

## Credits and license

Uses Browser Use’s Browser Harness runtime, distributed under its upstream MIT license.

Hermes integration and host orchestration are MIT licensed.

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
