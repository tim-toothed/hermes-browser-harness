"""FIFO admission shared by task daemons, scoped to a browser and site."""
import hashlib
import ipaddress
import os
import sqlite3
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import psutil


@lru_cache(maxsize=1)
def _rules():
    lines = Path(__file__).with_name('public_suffix_list.txt').read_text('utf8').splitlines()
    return {line.encode('idna').decode() for line in lines if line and not line.startswith('//')}


@lru_cache(maxsize=256)
def site(host):
    host = host.rstrip('.').lower()
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    parts = host.encode('idna').decode().split('.')
    rules = _rules()
    for i in range(len(parts)):
        suffix = '.'.join(parts[i:])
        if '!' + suffix in rules:
            return suffix
        if suffix in rules or '*.' + '.'.join(parts[i+1:]) in rules:
            return '.'.join(parts[max(0, i-1):])
    return '.'.join(parts[-2:])


def alive(pid, birth):
    try:
        process = psutil.Process(pid)
        return process.create_time() == birth and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True


class SiteQueue:
    def __init__(self, directory):
        self.path = directory / 'sites.sqlite'
        self.browser = os.environ.get('BH_VERIFIED_WS', '')
        self.pid = os.getpid()
        self.birth = psutil.Process().create_time()
        self.held = set()

    def _key(self, url):
        parsed = urlsplit(url.removeprefix('blob:').replace(chr(92), '/'))
        if parsed.scheme not in ('http', 'https'):
            return None
        if not parsed.hostname or '%' in parsed.hostname:
            raise ValueError('Expected a canonical HTTP host')
        return hashlib.sha256((self.browser + '|' + site(parsed.hostname)).encode()).hexdigest()

    def cancel(self, url):
        key = self._key(url)
        if not key or key in self.held or not self.path.exists():
            return
        db = sqlite3.connect(self.path, timeout=1)
        try:
            with db:
                db.execute('DELETE FROM queue WHERE site=? AND pid=? AND birth=? AND waiter<>0',
                           (key, self.pid, self.birth))
        finally:
            db.close()

    def admit(self, url, caller, *, enqueue=True):
        key = self._key(url)
        if not key or key in self.held:
            return True
        try:
            return self._reserve(key, caller, enqueue)
        except sqlite3.OperationalError as exc:
            # The client polls site_wait within the outer execution deadline.
            # Never translate errors after a browser dispatch into a retry.
            if getattr(exc, 'sqlite_errorcode', 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                return False
            raise

    def _reserve(self, key, caller, enqueue):
        db = sqlite3.connect(self.path, timeout=.1)
        try:
            db.execute('CREATE TABLE IF NOT EXISTS queue (ticket INTEGER PRIMARY KEY AUTOINCREMENT, site TEXT, pid INTEGER, birth REAL, waiter INTEGER, started REAL, UNIQUE(site,pid,birth))')
            # Finish the read before OS probes. A promoted ticket changes waiter;
            # never delete it using the stale identity of a departed caller.
            snapshot = db.execute('SELECT ticket,pid,birth,waiter,started FROM queue'
                                  + ('' if self.held else ' WHERE site=?'),
                                  () if self.held else (key,)).fetchall()
            dead = [(ticket, waiter) for ticket, pid, birth, waiter, started in snapshot
                    if not alive(pid, birth) or (waiter and not alive(waiter, started))]
            started = psutil.Process(caller).create_time() if enqueue else 0
            with db:
                db.execute('BEGIN IMMEDIATE')
                if dead:
                    db.executemany('DELETE FROM queue WHERE ticket=? AND waiter=?', dead)
                rows = db.execute('SELECT ticket,pid FROM queue WHERE site=? ORDER BY ticket', (key,)).fetchall()
                first = rows[0][1] if rows else None
                if first not in (None, self.pid) and not enqueue:
                    return False
                if first not in (None, self.pid) and self.held and not any(row[1] == self.pid for row in rows):
                    # Wait even on a second site unless the wait would form a cycle.
                    edges = {}
                    tails = {}
                    for resource, pid in db.execute('SELECT site,pid FROM queue ORDER BY ticket'):
                        if resource in tails:
                            edges.setdefault(pid, set()).add(tails[resource])
                        tails[resource] = pid
                    pending = [tails.get(key, first)]
                    seen = set()
                    while pending:
                        owner = pending.pop()
                        if owner == self.pid:
                            raise RuntimeError('Circular site wait; end task and verify state. Command not sent.')
                        if owner not in seen:
                            seen.add(owner)
                            pending.extend(edges.get(owner, ()))
                granted = first in (None, self.pid)
                waiter = 0 if granted else caller
                if not granted and any(pid == self.pid for _, pid in rows):
                    return False
                db.execute('INSERT OR IGNORE INTO queue(site,pid,birth,waiter,started) VALUES(?,?,?,?,?)',
                           (key,self.pid,self.birth,waiter,started if waiter else 0))
                if granted:
                    db.execute('UPDATE queue SET waiter=0 WHERE site=? AND pid=?', (key,self.pid))
            if granted:
                self.held.add(key)
            return granted
        finally:
            db.close()

    def release(self):
        if self.path.exists():
            db = sqlite3.connect(self.path, timeout=2)
            try:
                with db:
                    db.execute('DELETE FROM queue WHERE pid=? AND birth=?', (self.pid,self.birth))
            finally:
                db.close()
