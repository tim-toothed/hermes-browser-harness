---
name: browser-human-access
description: Share managed Chrome for human viewing and login.
---

# Human browser access

Use when the user requests browser viewing/control or human authorization is required. Use Browser Harness for ordinary automation. This Linux workflow requires the local share broker and HTTPS ingress; Windows access is not defined by this skill.

## Create access

1. Use `terminal` to request one share from the local broker. Set `target_url` to the requested site; use `https://example.com` when no site was specified:

```bash
curl -fsS -X POST http://127.0.0.1:8790/v1/shares   -H 'Content-Type: application/json'   --data '{"kind":"remote_access","target_url":"https://example.com","ttl_seconds":600}'
```

2. Require `share_id`, an HTTPS `public_url`, `otp` and `expires_at` in the response. Send the URL and OTP to the requesting user, explain the returned expiry and that “done” closes access. Do not consume the OTP with a verification login. Keep the share ID in task context for revocation; do not persist the URL or OTP in files, memory or diagnostic logs.
3. Explain that a new share replaces the previous one. Access uses the same managed Chrome; do not launch or import another browser profile.

## Close access

When the user says they are done or asks to close access, use `terminal`:

```bash
curl -fsS -X POST http://127.0.0.1:8790/v1/shares/SHARE_ID/revoke
```

Require `revoked=true`. Revocation and expiry close the share-owned target; preserve unrelated tabs and tasks. Never issue direct CDP/VNC/noVNC endpoints.

## Errors and diagnostics

- If the broker cannot be reached, report that local Remote Access is unavailable; inspect the listener and service error. Do not substitute an unprotected endpoint.
- If creation fails or required response fields are missing, report the returned error without secrets; do not invent a URL, OTP or expiry.
- HTTPS ingress is deployment-owned. The broker reads `REMOTE_ACCESS_PUBLIC_BASE`. A missing/expired/revoked share alone does not establish a node outage.
- If revocation returns false, inspect that exact share's state before claiming access was closed. Do not revoke unrelated shares or stop Chrome globally.
