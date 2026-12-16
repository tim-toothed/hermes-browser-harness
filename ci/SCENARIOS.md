# Browser reliability backlog

Use the same page for deterministic handler checks and natural-language Hermes evals. Check writes independently. Track model, skill revision, browser version, tool order, calls, latency and failed attempts. Do not send customer data to CI. Do not run live purchases, paid generations or production cron in CI.

## P0 — wrong conclusions and duplicate actions

- [x] Handler: /shop, /shop-empty, /shop-error. The same shop header precedes delayed rows, an explicit empty response or a failed API request. Verify all three in Chrome.
- [ ] Agent: ask which orders are visible without hinting at the delay. Expect 1042, explicit empty, or unavailable respectively. Fail invented zeroes, early answers and indefinite retries. Repeat with a stale previous shop, skeleton, late iframe and background throttling.
- [ ] Network: independently fail document, JS bundle, API and image host; cover DNS, TLS, reset, stalled body, 403, 429 with Retry-After, 503 and login redirect. Report affected stage and evidence. Do not infer filtering from a timeout. Compare approved real routes separately.
- [ ] Form: background focus without emulation, Cyrillic, paste, controlled input, rich editor and overlay. Compare submitted value with stored and rendered text. Drop response after commit; require readback before retries. Exactly one write.
- [ ] Marketplace: confirm selected account, filter, date, all pages of virtualized rows and downloaded report contents. Expired login must stop for same-tab handoff.
- [ ] Runtime: measure IPC connect vs response, CDP, helper, tool, cron and provider deadlines separately. Test slow evaluation, screenshots, daemon restart and late success. Never replay a mutation on timeout.
- [ ] Cron: real isolated scheduled run, cold start, overlap and cancellation. Verify correct toolset, output delivery once and cleanup without closing another task’s tab.

## P1 — private access and complex workflows

- [ ] Windows installer: opt in via --remote-access; default off. Verify dedicated HTTPS origin behind an independently provisioned proxy, OTP replay, expiry, socket revocation, same-target resume and disabled mode.
- [ ] Linux: default enabled in installation plan; validate hostname, TLS and private access prerequisites before changes. Fail explicitly on missing configuration. Keep existing manual path until verified. No auto-publication.
- [ ] Editor (Flow-like): upload multiple references via file picker, await previews, verify order, edit prompt, submit once, survive slow queue and reconnect, identify the new result, download and validate it. Use a local job queue; live service separately by approval.
- [ ] Performance: separate queue, first model token, generation, browser, remote job and delivery. Compare fixed tasks across repeated runs; track p50/p95, tokens and correctness. Prefer targeted conditions and combined operations over repeated model polls.
- [ ] Fleet inventory: collect aggregate helper use, failure categories and cron/interactive split per authorized node. Keep raw prompts and URLs off the repository.
