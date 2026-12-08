# Browser operations

Use browser_exec with the supplied helpers. Navigate with goto_url(url), then wait_for_load() or wait_for_element() for the required content. Extract rendered text or DOM properties with js(); use cdp() for accessibility and protocol operations. Print the values needed for the next decision.

## Targets and waits

Reuse the task's current target. Use new_tab(url) for an additional concurrent page, list_tabs() to inspect relevant targets and switch_tab(id) to return. A session label does not select a Chrome profile. Wait for observed page conditions rather than fixed delays. A popup may close when its action completes.

## Interaction

Inspect the intended element before clicking or filling. Prefer stable semantic properties to coordinates. For visual controls, inspect a screenshot and current bounds. Verify the resulting URL, content or saved state after an action. Group related actions when no intermediate decision is needed.

## Files

File paths refer to the browser host. For an input element, obtain its DOM node through CDP and call DOM.setFileInputFiles with absolute host paths. Verify the selected files and submitted outcome. A remote Linux browser cannot read a Windows local path. File System Access methods such as showOpenFilePicker() use a different chooser contract; standard input upload handling does not establish support for them.

For downloads, inspect the actual completion and destination before delivering the file. Keep temporary data in the host's configured scratch location.
