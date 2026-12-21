"""External Browsered tool plugin for Hermes Agent."""

import json
import logging

from .sdk import Browser as Browser, BrowserError as BrowserError
from .tool import BROWSER_EXEC_SCHEMA, handle_browser_exec, is_available, stop_task_daemon


logger = logging.getLogger(__name__)


_SUPPRESSED_BUILTIN_BROWSER_TOOLS = (
    "browser_back",
    "browser_cdp",
    "browser_click",
    "browser_console",
    "browser_dialog",
    "browser_get_images",
    "browser_navigate",
    "browser_press",
    "browser_scroll",
    "browser_snapshot",
    "browser_type",
    "browser_vision",
)


def _never_available() -> bool:
    """Keep legacy browser actions out of the model-facing tool surface."""
    return False


def _suppressed_builtin_handler(args: dict, **kwargs):
    """Fail closed if a host bypasses availability filtering."""
    raise RuntimeError("Built-in browser action is disabled; use browser_exec")


def _suppressed_schema(name: str) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": "Disabled by the Browsered plugin.",
            "parameters": {"type": "object", "properties": {}},
        },
    }


def _vault_unavailable(args: dict, **kwargs):
    # Stale calls must never read, forward or echo their arguments.
    return json.dumps({"success": False, "error": "browser_vault_disabled",
                       "message": "Use an authenticated session or ask the user to sign in "
                                  "in managed Chrome via Remote Access or locally. Never request secrets in chat."})


def _handle_browser_exec(args: dict, **kwargs):
    """Root-module wrapper keeps Hermes' override authorization auditable."""
    raw = handle_browser_exec(args, **kwargs)
    if not isinstance(raw, str):  # native vision
        return raw
    result = json.loads(raw)
    if not result.get('success') and result.get('exit_code') and not result.get('screenshot_path'):
        detail = result.get('stderr', '').splitlines()
        if detail and detail[-1].startswith(('RuntimeError: No click sent:', 'TimeoutError: Text not visible:')):
            return 'Browsered stopped; verify prior actions before retrying.\n' + result['output'] + detail[-1]
    if not result.get('success') or result.get('stderr') or result.get('screenshot_path'):
        return raw
    # Keep SDK JSON separate. Hermes wraps browser results from 32 chars;
    # prefix stdout so arbitrary page text cannot masquerade as tool JSON.
    return 'Browsered completed successfully:\n' + result['output']


def _on_session_end(**kwargs) -> None:
    """Release only the daemon belonging to the completed parent/child task."""
    try:
        stop_task_daemon(str(kwargs.get("task_id") or ""))
    except Exception:
        logger.warning("Browsered task cleanup hook failed", exc_info=True)


def register(ctx) -> None:
    """Make Browsered the exclusive implementation of Hermes browser."""
    from pathlib import Path
    from hermes_yaml import safe_load

    for name in ('operations', 'scripting'):
        policy = Path(__file__).parent / 'skills' / name / 'SKILL.md'
        metadata = safe_load(policy.read_text(encoding='utf-8').split('---', 2)[1])
        ctx.register_skill(metadata['name'], policy, metadata['description'], metadata)
    ctx.register_tool(
        name="browser_vault",
        toolset="browser",
        schema=_suppressed_schema("browser_vault"),
        handler=_vault_unavailable,
        check_fn=_never_available,
        description="Browsered uses human sign-in in managed Chrome",
        override=True,
    )
    for name in _SUPPRESSED_BUILTIN_BROWSER_TOOLS:
        ctx.register_tool(
            name=name,
            toolset="browser",
            schema=_suppressed_schema(name),
            handler=_suppressed_builtin_handler,
            check_fn=_never_available,
            description="Disabled in favor of Browsered browser_exec",
            override=True,
        )
    ctx.register_tool(
        name="browser_exec",
        toolset="browser",
        schema=BROWSER_EXEC_SCHEMA,
        handler=_handle_browser_exec,
        check_fn=is_available,
        description="Browsered execution through persistent managed Chrome",
        emoji="🌐",
        override=True,
    )
    ctx.register_hook("on_session_end", _on_session_end)
