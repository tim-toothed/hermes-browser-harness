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

Requires Hermes Agent.

```bash
hermes plugins install tim-toothed/hermes-browser-harness
hermes plugins enable browser-harness --allow-tool-override
```

Then install the Chrome host package for your platform.

### Verify activation

Start a **new Hermes chat** and ask it to use `browser_exec` to open `https://example.com` and return the page title. Verify the actual tool result, not only the assistant's summary. Existing sessions may retain their previous tool set.

Some Hermes versions run `hermes plugins doctor browser-harness` under a temporary `HERMES_HOME` without the installed profile's override permission. In that case Doctor can report a `browser_back` override conflict even after `hermes plugins enable browser-harness --allow-tool-override`. This diagnostic alone does not establish a runtime failure. Confirm the permission in the intended profile and perform the fresh-chat check above. If the real invocation also fails, investigate that error; do not ignore it or disable override safeguards. The first invocation may bootstrap the bundled runtime's Python environment.

Install from the repository root; this repository has no `community` installation subdirectory.

### Windows

Uses installed Google Chrome and a persistent agent-owned profile.

```powershell
cd "$env:LOCALAPPDATA\hermes\plugins\browser-harness"
& "$env:LOCALAPPDATA\hermes\hermes-agent\venv\Scripts\python.exe" .\install-windows.py
```

### Linux

Supports Debian/Ubuntu amd64 with systemd.

```bash
cd ~/.hermes/plugins/browser-harness
sudo ./install-linux.sh
```

The host installers configure the browser toolset for CLI and Telegram. Restart the active Hermes process through your installation’s normal launcher after setup.

### First run

Ask Hermes:

```text
Use Browser Harness to open https://example.com
and report the page title and visible text.
```

## Remote access

On Linux, connect to the same Chrome session the agent is using. Open a temporary HTTPS link, authenticate with an OTP, and complete a login or another manual step. The agent can then continue in that session.

### Setup

The included installer configures **Caddy for HTTPS** and **Certbot for certificate issuance and automatic renewal**. It supports a public server IP or a domain. A domain is optional.

Requirements:
- Hermes installed at `/root/.hermes`, with its runtime and `uv` available.
- Inbound TCP **80** for certificate validation and renewal.
- Inbound TCP **443** for HTTPS.
- A public IP or domain pointing to this server.

Open the ports in both the host and hosting-provider firewalls. The installer does not configure external firewalls or DNS.

**If Caddy already serves other sites on this server, review its configuration first.** The installer stops the default `caddy.service` and runs Caddy through its own `remote-access-gateway.service`.

```bash
cd /root/.hermes/plugins/browser-harness

sudo ./install-remote-access-linux.sh install \
  --target-hostname "$(hostname)" \
  --public-host YOUR_PUBLIC_IP_OR_DOMAIN \
  --acme-email YOUR_EMAIL \
  --confirm-http01 \
  --confirm-install
```

Replace the public host and email placeholders. To register without a contact email, replace `--acme-email YOUR_EMAIL` with `--acme-without-email`.

### Verify

```bash
sudo ./install-remote-access-linux.sh check \
  --target-hostname "$(hostname)" \
  --public-host YOUR_PUBLIC_IP_OR_DOMAIN
```

Then ask Hermes:

```text
Open https://example.com and give me browser access for 10 minutes.
```

Open the returned link from another device, enter the OTP, and confirm that Chrome is visible and interactive.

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

- **Browser-only remote access.** Replace noVNC with [Browserface](https://github.com/browserface/browserface), a browser-focused remote interface. Extension visibility remains a blocker for the migration.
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
