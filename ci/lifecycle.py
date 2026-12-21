"""Run from the pinned Hermes checkout with a disposable HERMES_HOME."""
import os
from pathlib import Path
import subprocess
import sys

repo = Path(__file__).resolve().parents[1]
home = Path(os.environ['HERMES_HOME'])
plugin = home / 'plugins/browsered'
origin = home.parent / 'browsered.git'


def run(*args):
    subprocess.run(args, check=True, stdin=subprocess.DEVNULL)


def git(path, *args):
    return subprocess.check_output(['git', '-C', path, *args], text=True).strip()


def verify(state):
    from hermes_cli.plugins_manifest import running_hermes_version
    from hermes_cli.plugins import discover_plugins
    from tools.registry import registry, discover_builtin_tools
    from agent.prompt_builder import build_skills_system_prompt
    assert running_hermes_version() == os.getenv('EXPECTED_HERMES', '0.23.0'), running_hermes_version()
    discover_builtin_tools()
    discover_plugins()
    active = state == 'enabled'
    assert plugin.is_dir() == (state != 'removed')
    catalog = build_skills_system_prompt()
    for skill in ('browsered:operations', 'browsered:scripting'):
        expected = active and (skill == 'browsered:operations' or (plugin/'skills/scripting/SKILL.md').exists())
        assert (skill in catalog) == expected, skill
    for name in ('browser_exec', 'browser_vault'):
        entry = registry.get_entry(name)
        assert entry, name
        if active:
            module = sys.modules[entry.handler.__module__]
            assert Path(module.__file__).resolve().parent == plugin.resolve(), name
            if name == 'browser_vault':
                assert not entry.check_fn()
        else:
            assert entry.handler.__module__ == {
                'browser_exec': 'tools.browser_use_cli',
                'browser_vault': 'tools.browser_vault_tool',
            }[name], name
    print('Verified:', state, flush=True)


def profile_probe():
    import json
    import secrets
    import shutil
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    profile = home / 'chrome-ci'
    data = {'user_data_dir': str(profile), 'profile_directory': 'Default'}
    registry = home / 'skills/browser-harness/browser-profiles.json'
    registry.parent.mkdir(parents=True, exist_ok=True)
    expected = {'default': 'agent', 'profiles': {'agent': {
        'label': 'Agent', 'description': 'Lifecycle profile', 'user_data_dir': str(profile)}}}
    registry.write_text(json.dumps(expected))
    config = home / 'config.yaml'
    import yaml
    settings = yaml.safe_load(config.read_text(encoding='utf-8')) or {} if config.exists() else {}
    settings.setdefault('browser', {})['harness'] = data
    config.write_text(yaml.safe_dump(settings), encoding='utf-8')
    cookie = 'session=' + secrets.token_hex(24)

    class Site(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path not in ('/login', '/account'):
                self.send_response(204)
                self.end_headers()
                return
            login = self.path == '/login'
            accepted = self.headers.get('Cookie') == cookie
            self.send_response(200 if login or accepted else 403)
            if login:
                self.send_header('Set-Cookie', cookie + '; HttpOnly; Max-Age=7200; Path=/')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(b'signed-in' if accepted else b'guest')

    site = ThreadingHTTPServer(('127.0.0.1', 0), Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    chrome = shutil.which('google-chrome') or os.getenv('CHROME_PATH', 'C:/Program Files/Google/Chrome/Application/chrome.exe')

    def visit(path):
        return subprocess.check_output([
            chrome, '--headless', '--no-first-run', '--disable-background-networking',
            '--user-data-dir=' + str(profile), '--dump-dom',
            f'http://127.0.0.1:{site.server_port}/{path}',
        ], timeout=45, stderr=subprocess.PIPE)

    def check():
        assert json.loads(registry.read_text()) == expected
        assert yaml.safe_load(config.read_text(encoding='utf-8'))['browser']['harness']['user_data_dir'] == str(profile)
        assert b'signed-in' in visit('account'), 'session lost'
        print('Profile and authenticated session retained', flush=True)

    assert b'guest' in visit('account')
    visit('login')
    check()
    return check


def main():
    if not __debug__:
        raise RuntimeError('Assertions required')
    if len(sys.argv) > 1:
        verify(sys.argv[1])
        return
    if home.exists() or origin.exists():
        raise SystemExit('Use a new disposable home and source directory')
    home.mkdir(parents=True)
    target = git(repo, 'rev-parse', 'HEAD')
    previous = git(repo, 'rev-parse', 'HEAD^')
    run('git', 'clone', '--bare', '--no-local', repo, origin)
    ref = 'refs/heads/lifecycle'
    git(origin, 'update-ref', ref, previous)
    git(origin, 'symbolic-ref', 'HEAD', ref)
    url = 'file://' + origin.absolute().as_posix()
    def step(state, *args):
        print('::group::' + args[0], flush=True)
        run(sys.executable, '-m', 'hermes_cli.main', 'plugins', *args)
        run(sys.executable, __file__, state)
        print('::endgroup::', flush=True)
    step('installed', 'install', url, '--yes-deps')
    assert git(plugin, 'rev-parse', 'HEAD') == previous
    enable = ('enable', 'browsered', '--allow-tool-override')
    step('enabled', *enable)
    check = profile_probe()
    git(origin, 'update-ref', ref, target, previous)
    step('enabled', 'update', 'browsered')
    assert git(plugin, 'rev-parse', 'HEAD') == target
    for asset in ('autoconsent.js', 'autoconsent.LICENSE', 'cookie_index.json', 'public_suffix_list.txt'):
        assert git(plugin, 'hash-object', 'browsered/' + asset) == git(repo, 'rev-parse', 'HEAD:browsered/' + asset), asset
    check()
    print('Updated:', previous, '->', target, flush=True)
    step('disabled', 'disable', 'browsered')
    step('enabled', *enable)
    step('disabled', 'disable', 'browsered')
    step('removed', 'remove', 'browsered')
    check()


if __name__ == '__main__':
    main()
