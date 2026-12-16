import json
import os
from pathlib import Path


def apply_profile_preferences(user_data_dir: Path, profile_directory: str) -> bool:
    """Apply additive managed-Chrome preferences without touching unrelated data."""
    owner = None
    if os.name != "nt" and user_data_dir.exists():
        stat = user_data_dir.stat()
        owner = (stat.st_uid, stat.st_gid)
    if not profile_directory or Path(profile_directory).name != profile_directory or profile_directory == "..":
        raise ValueError("Invalid managed Chrome profile directory")
    profile_dir = user_data_dir / profile_directory
    profile_dir.mkdir(parents=True, exist_ok=True)
    downloads_dir = (user_data_dir / "Downloads").resolve()
    downloads_dir.mkdir(parents=True, exist_ok=True)
    if owner is not None:
        os.chown(profile_dir, *owner)
        os.chown(downloads_dir, *owner)
    path = profile_dir / "Preferences"
    if path.is_file():
        try:
            preferences = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Managed Chrome Preferences cannot be read: {exc}") from exc
        if not isinstance(preferences, dict):
            raise RuntimeError("Managed Chrome Preferences root must be an object.")
    else:
        preferences = {}

    desired = {
        ("credentials_enable_service",): False,
        ("credentials_enable_autosignin",): False,
        ("profile", "password_manager_enabled"): False,
        ("translate", "enabled"): False,
        ("profile", "default_content_setting_values", "notifications"): 2,
        ("session", "restore_on_startup"): 5,
        ("browser", "has_seen_welcome_page"): True,
        ("profile", "exit_type"): "Normal",
        ("profile", "exited_cleanly"): True,
        ("download", "default_directory"): str(downloads_dir),
        ("download", "prompt_for_download"): False,
        ("download", "directory_upgrade"): True,
    }
    changed = False
    for keys, value in desired.items():
        node = preferences
        for key in keys[:-1]:
            child = node.get(key)
            if child is None:
                child = {}
                node[key] = child
            elif not isinstance(child, dict):
                raise RuntimeError(f"Managed Chrome Preferences conflicts at {'.'.join(keys[:-1])}.")
            node = child
        if node.get(keys[-1]) != value:
            node[keys[-1]] = value
            changed = True
    if not changed:
        return False

    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(
            json.dumps(preferences, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        if owner is not None:
            os.chown(temporary, *owner)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return True
