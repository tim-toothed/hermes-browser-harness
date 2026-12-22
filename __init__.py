"""External Browsered tool plugin for Hermes Agent."""

import json
import logging

from .native import cleanup as stop_task_daemon
from .native import execute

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
    return execute(args, kwargs.get('task_id'))


def _access(args, **kwargs):
    from .native import access
    return access(args, kwargs.get('task_id'))


def _on_session_end(**kwargs) -> None:
    """Release only the daemon belonging to the completed parent/child task."""
    try:
        stop_task_daemon(str(kwargs.get("task_id") or ""))
    except Exception:
        logger.warning("Browsered task cleanup hook failed", exc_info=True)


def register(ctx) -> None:
    """Route the stock Hermes browser through a managed task endpoint."""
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
    from tools import browser_use_cli as native

    from .tool import BROWSER_EXEC_SCHEMA

    params = native.BROWSER_EXEC_SCHEMA['parameters']
    profile = BROWSER_EXEC_SCHEMA['parameters']['properties']['profile_id']
    schema = {**native.BROWSER_EXEC_SCHEMA, 'description': native._dynamic_schema_overrides()['description'],
              'parameters': {**params, 'properties': {**params['properties'], 'profile_id': profile}}}
    ctx.register_tool(name='browser_access', toolset='browser', handler=_access,
        schema={'name': 'browser_access', 'description': 'Transfer a managed tab for human input or resume it.',
                'parameters': {'type': 'object', 'properties': {
                    'profile_id': profile,
                    'action': {'type': 'string', 'enum': ['park', 'share', 'revoke', 'resume', 'leave_open']},
                    'share_id': {'type': 'string', 'description': 'Linux share returned by share; required for revoke'},
                    'handoff_id': {'type': 'string', 'description': 'Required for revoke and resume'}}, 'required': ['action']}})
    ctx.register_tool(
        name="browser_exec",
        toolset="browser",
        schema=schema,
        handler=_handle_browser_exec,
        check_fn=native.browser_exec_available,
        description=schema['description'],
        emoji="🌐",
        override=True,
    )
    ctx.register_hook("on_session_end", _on_session_end)
