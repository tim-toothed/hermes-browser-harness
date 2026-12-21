"""Synchronous SDK for trusted Hermes scripts. One context per run."""
import json
import os
import uuid

import psutil

from . import tool


class BrowserError(RuntimeError):
    """The operation failed or its outcome is unknown. Never replay a write."""


class Browser:
    def __init__(self, *, timeout_s=300):
        if type(timeout_s) is not int or not 5 <= timeout_s <= 1800:
            raise ValueError('timeout_s must be an integer from 5 to 1800')
        self.timeout_s = timeout_s
        self._task = None

    def __enter__(self):
        if self._task:
            raise BrowserError('Context already active')
        self._task = 'script-' + uuid.uuid4().hex
        self._owner = (os.getpid(), psutil.Process().create_time())
        return self

    def __exit__(self, exc_type, exc, tb):
        task, self._task = self._task, None
        if self._owner[0] == os.getpid():
            try:
                if not tool.finish_script(task):
                    raise BrowserError("Browser cleanup incomplete; do not replay writes")
            except Exception as cleanup:
                if exc is None:
                    raise
                exc.add_note(f"Browser cleanup also failed: {cleanup}")

    def _call(self, name, *args, **kwargs):
        if not self._task or self._owner[0] != os.getpid():
            raise BrowserError('Use with Browser() in the owning process')
        # Only fixed method names become code. Data stays in Python literals.
        code = (f'import json\nvalue = {name}(*{args!r}, **{kwargs!r})\n'
                'print(json.dumps(value, allow_nan=False))')
        raw = tool.handle_browser_exec({'code': code, 'timeout_s': self.timeout_s},
                                       task_id=self._task, script_owner=self._owner)
        result = json.loads(raw)
        if not result.get('success'):
            detail = result.get('error') or result.get('stderr') or 'Browser action failed'
            raise BrowserError(detail.strip().splitlines()[-1])
        return json.loads(result['output'].splitlines()[-1])

    def goto_url(self, url):
        result = self._call('goto_url', url)
        if result.get('errorText'):
            raise BrowserError(result['errorText'])
        return result

    def wait_for_element(self, selector, timeout=10, *, visible=False):
        if not self._call('wait_for_element', selector, timeout, visible=visible):
            raise TimeoutError('Expected element did not appear')
        return True

    def autoconsent(self, *, reject=False, acknowledge=False):
        return self._call('autoconsent', reject=reject, acknowledge=acknowledge)

    def js(self, expression):
        return self._call('js', expression)

    def snapshot(self, selector='body'):
        return self._call('snapshot', selector)

    def fill(self, ref, text):
        return self._call('fill', ref, text)

    def click(self, ref, **options):
        return self._call('click', ref, **options)

    def submit_once(self, target, **options):
        return self._call('submit_once', target, **options)
