"""Refresh the offline AdGuard Cookie Notices CSS subset. Run from repo root."""
import json
import re
from pathlib import Path
from urllib.request import urlopen

URL = 'https://filters.adtidy.org/extension/chromium/filters/18.txt'


def build(lines):
    index = {}
    for line in lines:
        domains, sep, selector = line.partition('##')
        if not sep or not re.fullmatch(r'[a-z0-9.,-]+', domains):
            continue
        # Simple CSS only, no procedural filters, extended CSS or scriptlets.
        if not re.fullmatch(r"""[a-zA-Z0-9_ .>#=^*'"\[\]-]{1,180}""", selector):
            continue
        # Avoid broad selectors for unrelated UI (e.g. generic fixed panels).
        if not re.search(r'cookie|consent|gdpr|privacy|куки', selector, re.I):
            continue
        for domain in domains.split(','):
            if '.' in domain and not domain.startswith('.'):
                index.setdefault(domain, []).append(selector)
    return index


if __name__ == '__main__':
    with urlopen(URL, timeout=30) as response:
        lines = response.read().decode().splitlines()
    version = next(x for x in lines if x.startswith('! Version:'))
    index = build(lines)
    if len(index) < 1000:
        raise ValueError('Unexpected filter size')
    data = dict(source=URL, version=version, license='GPL-3.0', domains=index)
    Path('browsered/cookie_index.json').write_text(json.dumps(data, sort_keys=True) + '\n', encoding='utf8')
    print(version, len(index), sum(k.endswith('.ru') for k in index))
