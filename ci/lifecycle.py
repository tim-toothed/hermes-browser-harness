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
    assert running_hermes_version() == '0.23.0', running_hermes_version()
    discover_builtin_tools()
    discover_plugins()
    active = state == 'enabled'
    assert plugin.is_dir() == (state != 'removed')
    assert ('browsered:operations' in build_skills_system_prompt()) == active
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
    git(origin, 'update-ref', ref, target, previous)
    step('enabled', 'update', 'browsered')
    assert git(plugin, 'rev-parse', 'HEAD') == target
    print('Updated:', previous, '->', target, flush=True)
    step('disabled', 'disable', 'browsered')
    step('enabled', *enable)
    step('disabled', 'disable', 'browsered')
    step('removed', 'remove', 'browsered')


if __name__ == '__main__':
    main()
