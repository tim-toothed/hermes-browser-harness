# Temporary browser control

Use when the user requests browser viewing/control or human authorization is required. Use Browsered for ordinary automation. For an explicit Windows link request, follow the Windows section below instead. Otherwise, for an existing task-owned page, call `print(handoff_tab(900))` in browser_exec as the last browser action of the turn. Keep the one-use handoff_id in this conversation's tool context only. Never send it to the user. It expires after 900 seconds, even if nobody replies. Do not observe or interact with the browser during manual input.

- Local desktop (including Windows): ask the user to finish on the activated managed Chrome tab and reply when done. No service, link or port setup is needed. If the window is not visible, have them open the managed Chrome window in their desktop session.
- Remote Linux: use the share request below with `handoff_id` instead of `target_url`. Revoke access before resuming. Never retry a failed handoff with the URL; that would lose page state.
- After confirmation, in the next task call `resume_tab("HANDOFF_ID")` before inspecting the result. Verify only nonsecret state. On cancellation after access ends, reclaim and finish the task so normal cleanup closes the tab. For expired or missing tabs, report the loss of state; never guess another tab.

## Reply format (Windows and Linux)

Reply in the original chat and thread unless asked otherwise. Use the user's language, exact HTTPS link, OTP with leading zeros and expiry with time zone.

```text
🌐 [Открыть браузер](ACCESS_URL)
Одноразовый код: `OTP`
Доступ действителен до EXPIRY.
Когда закончите, напишите мне, чтобы я закрыл доступ.
```

## Windows

On explicit owner request, explain that all profile tabs are accessible and anyone in the chat with network access could use the code and link. Run `print(remote_handoff())` last. Keep the handoff ID internal.

On completion or cancellation, confirm `revoke_remote(handoff_id)` before `resume_tab(handoff_id)` in the next task. Viewer: up to 10 minutes; reclaim the tab within 15 minutes.

## Share an existing page (Linux broker only)

```bash
curl -fsS -X POST http://127.0.0.1:8790/v1/shares -H 'Content-Type: application/json' --data '{"kind":"remote_access","handoff_id":"HANDOFF_ID","ttl_seconds":600}'
```

Follow steps 2 and 3 below. This requires the updated broker on the same host and managed CDP endpoint.

## Create access to a fresh URL (Linux only, no existing page)

1. Use `terminal` to request one share from the local broker. Set `target_url` to the requested site; use `https://example.com` when no site was specified:

```bash
curl -fsS -X POST http://127.0.0.1:8790/v1/shares   -H 'Content-Type: application/json'   --data '{"kind":"remote_access","target_url":"https://example.com","ttl_seconds":600}'
```

2. Require `share_id`, an HTTPS `public_url`, `otp` and `expires_at` in the response. Send the URL and OTP to the requesting user, state the expiry and ask them to tell you when finished so you can close access. Use their language and call the OTP a one-time code for opening the browser. Do not require a specific English reply. Do not consume the OTP with a verification login. Keep the share ID in task context for revocation; do not persist the URL or OTP in files, memory or diagnostic logs.
3. URL-only shares replace other URL-only shares. Finish an existing handoff share before starting another. Access uses the same managed Chrome; do not launch or import another browser profile.

## Close access

When the user says they are done or asks to close access, use `terminal`:

```bash
curl -fsS -X POST http://127.0.0.1:8790/v1/shares/SHARE_ID/revoke
```

Require `revoked=true`. Revocation and expiry close URL-only targets and return borrowed tabs to the runtime until their original deadline; preserve unrelated tabs and tasks. Use the broker URL rather than a direct transport endpoint.

## Troubleshooting

See [viewer failures](diagnostics.md). The Linux broker reads `REMOTE_ACCESS_PUBLIC_BASE`; HTTPS ingress is deployment-owned.
