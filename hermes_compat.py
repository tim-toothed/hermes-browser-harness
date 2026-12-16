"""Host policy boundaries without equivalent public plugin APIs.

Keep these imports visible to Hermes validation. Do not duplicate policy or
infer the active model from static config (routing can change per turn).
"""
import logging

logger = logging.getLogger(__name__)


def blocked_url(urls):
    if not urls:
        return None
    try:
        from tools.browser_url_policy import evaluate_url_safety

        for url in urls:
            decision = evaluate_url_safety(url)
            if decision is not None:
                return decision.get("error") or "Blocked: unsafe URL"
    except Exception as exc:
        logger.warning("Hermes URL policy unavailable: %s", type(exc).__name__)
        return "Blocked: Hermes URL policy unavailable; check host compatibility."
    return None


def accepts_screenshots():
    try:
        from tools.vision_tools import _should_use_native_vision_fast_path

        return _should_use_native_vision_fast_path() is True
    except Exception as exc:
        logger.warning("Hermes vision routing unavailable: %s", type(exc).__name__)
        return False
