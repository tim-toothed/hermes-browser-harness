"""Run in a disposable Linux build directory with Node 22.23.5 and Python."""
import hashlib
from pathlib import Path
import subprocess
import sys
import zipfile

pin = '479c79fb8475fcece67181d63462c2dd1ae28346'
source = 'f4b5775af4231bd10c6fd0a36dbcba00dc05abf96a4942d1e3383a73677c3fa1'

def run(*args):
    subprocess.run(args, check=True)

run('curl', '-fsSL', '--retry', '2', f'https://github.com/tim-toothed/browserface/archive/{pin}.tar.gz', '-o', 'source.tar.gz')
if hashlib.sha256(Path('source.tar.gz').read_bytes()).hexdigest() != source:
    raise SystemExit('Unexpected Browserface source')
run('tar', 'xzf', 'source.tar.gz', '--strip-components=1')
run('npm', 'ci', '--include=dev', '--no-audit')
run('npm', 'run', 'build')
run('npm', 'prune', '--omit=dev', '--ignore-scripts', '--no-audit')
output = Path(sys.argv[1])
with zipfile.ZipFile(output, 'w') as archive:
    for root in ('package.json', 'README.md', 'dist', 'node_modules'):
        path = Path(root)
        for item in sorted(path.rglob('*')) if path.is_dir() else [path]:
            if not item.is_file() or item.is_symlink() or item.name == '.package-lock.json' or '.bin' in item.parts:
                continue
            archive.writestr(zipfile.ZipInfo(item.as_posix()), item.read_bytes(), zipfile.ZIP_DEFLATED, 9)
print(hashlib.sha256(output.read_bytes()).hexdigest(), output.stat().st_size)
