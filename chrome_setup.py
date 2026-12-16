"""Windows Chrome discovery and consent-based system installation."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request

MSI = 'https://dl.google.com/chrome/install/googlechromestandaloneenterprise64.msi'


def candidates():
    import winreg
    for variable in ('ProgramW6432', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        if base := os.environ.get(variable):
            yield Path(base) / 'Google/Chrome/Application/chrome.exe'
    key = r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe'
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as handle:
                    value, kind = winreg.QueryValueEx(handle, '')
            except FileNotFoundError:
                continue
            if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                path = Path(os.path.expandvars(value.strip().strip('"')))
                if path.is_absolute() and not path.drive.startswith('\\') and path.name.lower() == 'chrome.exe':
                    yield path


def powershell(script, path):
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    result = subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command',
                             "$ErrorActionPreference='Stop';" + script],
                            env={**os.environ, 'BH_CHROME_PATH': str(path)},
                            capture_output=True, text=True, errors='replace', timeout=120)
    if result.returncode:
        raise RuntimeError(f'Chrome verification or installation failed: {result.stderr.strip()[:400]}')
    return result.stdout.strip()


VERIFY = r"""
$s = Get-AuthenticodeSignature -LiteralPath $env:BH_CHROME_PATH
if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch '(^|,\s*)O=Google LLC(,|$)') {
    throw ('Expected valid Google LLC signature: ' + $s.Status)
}
"""


def discover():
    for path in candidates():
        if path.is_file():
            path = path.resolve(strict=True)
            powershell(VERIFY + "if ((Get-Item -LiteralPath $env:BH_CHROME_PATH).VersionInfo.ProductName -ne 'Google Chrome') {throw 'Unexpected Chrome product'}", path)
            return path
    return None


def download_verified(directory):
    path = Path(directory) / 'GoogleChrome.msi'
    with urllib.request.urlopen(MSI, timeout=60) as response, path.open('xb') as out:
        if response.status != 200 or not response.url.startswith('https://dl.google.com/'):
            raise RuntimeError('Unexpected Google Chrome download response')
        while data := response.read(1024 * 1024):
            if out.tell() + len(data) > 512 * 1024 * 1024:
                raise RuntimeError('Oversized Chrome installer')
            out.write(data)
        if response.headers.get('Content-Length') and out.tell() != int(response.headers['Content-Length']):
            raise RuntimeError('Incomplete Chrome installer')
    with path.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != 'd5659ce5fff6c59a2a74a5e7c3c8ae5d0d353a1fb8700240b9a01090ba17e701':
            raise RuntimeError('Chrome MSI changed. Install Chrome manually from Google and rerun setup.')
    powershell(VERIFY, path)
    return path


def resolve_chrome(check_only=False):
    if chrome := discover():
        return chrome
    arch = os.environ.get('PROCESSOR_ARCHITEW6432') or os.environ.get('PROCESSOR_ARCHITECTURE', '')
    if check_only or arch.upper() != 'AMD64' or not sys.stdin or not sys.stdin.isatty():
        raise RuntimeError('Chrome missing. Install Google Chrome manually or run setup interactively on Windows x64.')
    print('Google Chrome is missing. System-wide installation requires administrator approval.\n'
          'https://policies.google.com/terms and https://www.google.com/chrome/terms/')
    if input('Accept the terms and install Google Chrome? [y/N] ').strip().lower() not in ('y','yes','да'):
        raise RuntimeError('Chrome installation declined')
    with tempfile.TemporaryDirectory(prefix='bh-chrome-') as tmp:
        path = download_verified(tmp)
        code = powershell(r"""
$lock = [IO.File]::Open($env:BH_CHROME_PATH,'Open','Read','Read')
try {
""" + VERIFY + r"""
    $argsMsi = '/i "' + $env:BH_CHROME_PATH + '" /qn /norestart'
    $proc = Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" -ArgumentList $argsMsi -Verb RunAs -Wait -PassThru
    $proc.ExitCode
} finally { $lock.Dispose() }
""", path)
        if code not in ('0', '3010'):
            raise RuntimeError(f'Chrome MSI exit code: {code}')
        if code == '3010':
            print('Chrome installation requested a restart.', file=sys.stderr)
    if chrome := discover():
        return chrome
    raise RuntimeError('Chrome installation completed but chrome.exe was not found')
