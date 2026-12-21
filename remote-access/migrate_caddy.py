"""Render a reviewed Caddy migration to stdout; never overwrite a shared gateway."""
from pathlib import Path
import sys


def migrate(text, routes):
    if text.count(routes) == 1:
        return text
    proxy = """ reverse_proxy https://127.0.0.1:8791 {
 header_up Host vps-broker.local
 transport http {
 tls_insecure_skip_verify
 tls_server_name vps-broker.local
 }
 }
 }
"""
    legacy = ''.join(' handle ' + path + ' {\n' + proxy
                     for path in ('/access/remote/*', '/v1/public/otp/*'))
    if text.count(legacy) != 1 or text.count('/access/remote/') != 1 or text.count('/v1/public/otp/') != 1:
        raise SystemExit('Unknown or mixed browser routes; review the proxy manually')
    return text.replace(legacy, routes)


if __name__ == '__main__':
    routes = Path(__file__).with_name('browsered.Caddyfile').read_text()
    sys.stdout.write(migrate(Path(sys.argv[1]).read_text(), routes))
