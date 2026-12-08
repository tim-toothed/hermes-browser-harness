---
name: secret-intake
description: Collect missing credentials through a temporary web form.
version: 0.1.0
author: tim-toothed
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [credentials, intake]
    related_skills: []
---

# Secret Intake

Use when the user needs to supply a credential for saving in the node's Hermes environment. Resolve existing credentials first using the available credential workflow. Browser logins belong to Browser Harness Remote Access.

## Prerequisites

The local Secret Intake service listens on port 8792 and has HTTPS ingress configured. The service writes submitted values to its configured environment file.

## Request credentials

1. Determine the variable names needed by the actual consumer and give each field a clear label. Create the request through `terminal`:

```bash
curl -fsS -X POST http://127.0.0.1:8792/v1/requests -H 'Content-Type: application/json' --data '{"fields":[{"name":"SERVICE_API_KEY","label":"Service API key"}],"ttl_seconds":600}'
```

2. Send the returned `public_url` to the user. Explain that it lasts ten minutes and that a new request replaces the previous open request. Keep `request_id` for checking completion.
3. After submission, use `terminal` to GET `http://127.0.0.1:8792/v1/requests/REQUEST_ID`. Inspect state and variable names; the response does not return secret values.
4. Once saved, exercise the intended consumer and report its result. Saving a variable alone does not establish that the credential works.

## Cancel and recover

Use `terminal` to POST `http://127.0.0.1:8792/v1/requests/REQUEST_ID/revoke` when cancelling. For expired requests, create a fresh link. If the service is unreachable, inspect `systemctl status secret-intake.service` and its journal on the target node.

## Verification

Check the returned request state and then the intended API operation. Keep submitted values out of chat and diagnostic output.
