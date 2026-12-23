# Browser operations

## Search, forms and action verification

- For search use `fill_input(css,text)` and `press_key("Enter")` on the verified search field. Check the results before continuing. Read relevant headers and cells together via JS. For an authorized write use `submit_once(css)` or `submit_once((x,y))`. The guard covers one logical submission per task. Use distinct stable `operation=` names only for distinct authorized operations. On a timeout or unknown result check the exact record or receipt read-only. Never retry by changing the operation key or input method.

- When asked to open a result, visit it and print its URL with the requested details. A link alone does not establish a visit. Keep writes scoped and verify the outcome before any retry.

- After the first unexpected click outcome, check for delayed success. Before retrying, visually inspect `print(inspect_click(x,y))` using viewport CSS coordinates, or `capture_screenshot()` for selector actions. The ring marks the requested point on the CURRENT page, not historical evidence. Compare the hit, overlay and intended control. Re-locate after layout changes. Never repeat a write whose outcome is unknown. Skip captures during sensitive entry.

Before typing into a background tab, call `cdp("Emulation.setFocusEmulationEnabled", enabled=True)` so keyboard input reaches the page. For ordinary form fields use `fill_input` and verify the field value before submitting. If it differs, correct it before clicking Save. Never read back passwords or authentication codes.

Use the task tab unless concurrent pages are needed. Check native selects via `selectedOptions` and editors via visible text. For canvas and icons use `capture_screenshot()` and current CSS coordinates. Check focus before typing. Never press Enter to troubleshoot a focused submit button.

Use absolute browser-host paths. For a visible file input use `upload_file('input[type=file]', absolute_host_path)`; for a verified drop area use `drop_file(css, absolute_path)`. Check the displayed attachment before sending. Wait for the final result. For a known file in an empty dedicated directory use `download_file(css, absolute_file_path)` instead of clicking separately. Verify actual bytes.

## Cookie banners (experimental)

Only when blocked by a cookie banner, probe with `autoconsent()`. If `detected` and refusal is authorized, `autoconsent(reject=True)` attempts one direct refusal. For `notice` only when authorized to acknowledge cookie notices, use `autoconsent(reject=True, acknowledge=True)` once. Prefer refusal; never acknowledge unrelated dialogs. After `dismissed` verify the intended control again. On uncertainty inspect without replay. Skip sign-in, challenges and checkout. Selected top-document selectors from DuckDuckGo Autoconsent 19.4.0 (browsered/autoconsent.js, MPL-2.0); no full engine or multistep flows.

## Focused reads, tabs and input

- After scrolling, compare the last visible item and inspect any loading indicator before continuing.
- `switch_tab(id)` attaches without foregrounding. `activate_tab(id)` only shows the tab. Use `switch_tab(id, activate=True)` for both. Close only your own disposable extra tabs with `close_tab(id)`. For a separate iframe target, `iframe_target(url_fragment)` returns the first match; verify ownership and identity before `js(expression, target_id=...)`. Never pass a missing ID: that reads the current page.
- For a known DOM key listener on a non-submitting control, `dispatch_key(selector, key, event)` sends a synthetic event. Check the effect.
- Keep temporary files in host scratch. `showOpenFilePicker()` is separate from standard file input upload.
