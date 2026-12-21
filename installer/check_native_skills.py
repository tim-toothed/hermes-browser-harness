"""Exercise the installed plugin in a fresh managed Hermes runtime without model calls."""
from pathlib import Path
import subprocess
from lib import runtime

argv = runtime()
root = Path(__file__).resolve().parents[1]
argv[-1] = argv[-1].split('runpy.run_module', 1)[0] + f'from pathlib import Path; root=Path({str(root)!r})\n' + """
from gateway.session_policy import render_launch_skills
from cron.scheduler import _build_job_prompt
from hermes_cli.plugins import discover_plugins, get_plugin_manager
from pathlib import Path
discover_plugins()
for bare in ('operations', 'scripting'):
    name = 'browsered:' + bare
    source = get_plugin_manager().find_plugin_skill(name)
    if not source or Path(source).resolve() != root / 'skills' / bare / 'SKILL.md':
        raise SystemExit('Wrong native skill source: ' + name)
    heading = next(line for line in Path(source).read_text().splitlines() if line.startswith('# '))
    launch = render_launch_skills({'skills': [name]}, 'browsered-preflight')
    cron = _build_job_prompt(dict(id='browsered-preflight', skills=[name], skill=name, prompt='Read only'))
    if heading not in launch or heading not in cron:
        raise SystemExit('Native preload failed: ' + name)
    print(name, 'fresh preload + cron OK')
"""
subprocess.run(argv, check=True)
