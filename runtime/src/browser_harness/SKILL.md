# Embedded runtime

This package executes code for the Hermes Browser Harness plugin. The installed `browser-harness` skill is the canonical agent workflow; load it through `skill_view`. It owns managed-profile selection, browser_exec usage and platform references. Read the canonical skill’s references/remote-access.md for human viewing or interactive authorization.

This file is CLI orientation, not a separately discoverable agent skill. Do not install a second runtime or use a cloud browser as a fallback for plugin errors.
