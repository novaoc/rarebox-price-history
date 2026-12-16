"""Verify the pending release against Git, including duplicate observations."""
import collections
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys

def git(*args, check=True):
    return subprocess.run(['git', *args], check=check, capture_output=True)

def observations(raw):
    data = json.loads(raw)
    return data.get('updated', ''), {
        (card, variant): collections.Counter(map(tuple, points))
        for card, variants in data['cards'].items()
        for variant, points in variants.items()
    }

def main():
    epoch = dt.date(1970, 1, 1)
    allowed = {(dt.date.fromisoformat(x) - epoch).days for x in sys.argv[1:]}
    names = git('diff', '--name-only', '-z', '--', 'data').stdout.decode().strip('\0').split('\0')
    if len(names) < 1000 or not allowed:
        raise SystemExit(f'Backfill unexpectedly small ({len(names)} files) or has no source dates')
    total = 0
    prior_total = 0
    for path in names:
        old = git('show', f'HEAD:{path}', check=False)
        before_stamp, before = observations(old.stdout) if old.returncode == 0 else ('', {})
        after_stamp, after = observations(Path(path).read_bytes())
        if before_stamp and before_stamp > after_stamp:
            raise SystemExit(f'Regressed update date: {path}')
        for key, points in before.items():
            prior_total += points.total()
            if points - after.get(key, collections.Counter()):
                raise SystemExit(f'Removed or changed a stored observation: {path} {key}')
        for key, points in after.items():
            added = points - before.get(key, collections.Counter())
            if any(day not in allowed for day, _ in added):
                raise SystemExit(f'Added an observation outside the selected source dates: {path}')
            total += added.total()
    if total < 1_000_000:
        raise SystemExit(f'Backfill unexpectedly small: {total} additions')
    print(f'Verified {len(names)} files: preserved {prior_total} observations; added {total}.')
if __name__ == '__main__':
    main()
