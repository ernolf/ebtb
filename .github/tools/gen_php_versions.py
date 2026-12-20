#!/usr/bin/env python3
"""Build php/versions.json from a checkout of php/web-php, from php/php-src and nextcloud/server.

usage: gen_php_versions.py [--extra <json>] <web-php dir> > versions.json

Every branch web-php knows maps to {"api": ..., "release": ..., "active": ..., "security": ..., "nextcloud": [...]}:
ZEND_MODULE_API_NO of Zend/zend_modules.h on the php-src branch PHP-X.Y, the dates as epochs of 00:00 UTC
and the Nextcloud majors whose version check accepts the branch. Entries of the extra file, for branches
whose php-src branch has no such header, win field by field.
"""
import datetime
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request

# the dates follow rules in code (overrides, two to four years after the release, the end of the year from 8.2
# on), so they are taken from the functions of include/branches.inc that releases/branches.php of php.net calls
BRANCHES = r'''
require $argv[1] . '/include/branches.inc';
$day = fn($date) => $date?->format('Y-m-d');
$out = [];
foreach (get_all_branches() as $releases) {
    foreach ($releases as $branch => $release) {
        $out[] = [
            'branch' => (string) $branch,
            'initial_release' => $day(get_branch_release_date($branch)),
            'active_support_end' => $day(get_branch_bug_eol_date($branch)),
            'security_support_end' => $day(get_branch_security_eol_date($branch)),
        ];
    }
}
echo json_encode($out);
'''
PHP_SRC = 'https://raw.githubusercontent.com/php/php-src/PHP-{branch}/Zend/zend_modules.h'
NC_GIT = 'https://github.com/nextcloud/server.git'
NC_RAW = 'https://raw.githubusercontent.com/nextcloud/server/{ref}/{path}'
# lib/versioncheck.php exists from stable12 on, the older branches check the version in index.php
NC_CHECK_FILES = ('lib/versioncheck.php', 'index.php')
# three generations of the check: PHP_VERSION_ID from stable18 on, version_compare with '<' / '>=' in stable12,
# version_compare compared to -1 elsewhere; the upper limit is exclusive in all of them
NC_MIN = re.compile(r"PHP_VERSION_ID\s*<\s*(\d+)"
                    r"|version_compare\(\s*PHP_VERSION\s*,\s*'([\d.]+)'\s*(?:\)\s*===\s*-1|,\s*'<'\s*\))")
NC_MAX = re.compile(r"PHP_VERSION_ID\s*>=\s*(\d+)"
                    r"|version_compare\(\s*PHP_VERSION\s*,\s*'([\d.]+)'\s*(?:\)\s*!==\s*-1|,\s*'>='\s*\))")
NC_MASTER = re.compile(r"\$OC_Version\s*=\s*(?:\[|array\()\s*(\d+)")
API = re.compile(r'#define\s+ZEND_MODULE_API_NO\s+(\d+)')


def fetch(url, missing_ok=False):
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.read().decode('utf-8')
    except urllib.error.HTTPError as err:
        if missing_ok and err.code == 404:
            return None
        sys.exit(f'{url}: {err}')
    except (urllib.error.URLError, OSError, UnicodeDecodeError) as err:
        sys.exit(f'{url}: {err}')


def epoch(value, where):
    if value is None:
        return None
    try:
        day = datetime.datetime.fromisoformat(value).date()
    except (TypeError, ValueError):
        sys.exit(f'{where}: no date: {value!r}')
    return int(datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.timezone.utc).timestamp())


def minor(match):
    """(major, minor) of a PHP_VERSION_ID or a version string."""
    if match[1]:
        return int(match[1]) // 10000, int(match[1]) // 100 % 100
    parts = match[2].split('.')
    return int(parts[0]), int(parts[1]) if len(parts) > 1 else 0


def nextcloud_ranges():
    heads = subprocess.run(['git', 'ls-remote', '--heads', NC_GIT], capture_output=True, text=True,
                           encoding='utf-8', check=True).stdout
    refs = {}
    for line in heads.splitlines():
        m = re.fullmatch(r'[0-9a-f]+\trefs/heads/(stable(\d+)|master)', line)
        if m and m[2]:
            refs[int(m[2])] = m[1]
        elif m:
            source = fetch(NC_RAW.format(ref='master', path='version.php'))
            major = NC_MASTER.search(source)
            if not major:
                sys.exit('nextcloud/server master: no $OC_Version in version.php')
            refs.setdefault(int(major[1]), 'master')
    if not refs:
        sys.exit(f'{NC_GIT}: no stable branches')
    ranges = {}
    for major, ref in sorted(refs.items()):
        for path in NC_CHECK_FILES:
            source = fetch(NC_RAW.format(ref=ref, path=path), missing_ok=True) or ''
            low, high = NC_MIN.search(source), NC_MAX.search(source)
            if low and high:
                ranges[major] = (minor(low), minor(high))
                break
        else:
            sys.exit(f'nextcloud/server {ref}: no PHP version check in {", ".join(NC_CHECK_FILES)}')
    return ranges


def main():
    args = sys.argv[1:]
    extra = {}
    if args[:1] == ['--extra'] and len(args) >= 2:
        with open(args[1], 'r', encoding='utf-8') as fh:
            extra = json.load(fh)
        args = args[2:]
    if len(args) != 1:
        sys.exit(__doc__.strip().splitlines()[2])
    web_php = args[0]
    # -n: no php.ini; UTC as on php.net, the dates are days without a time
    run = subprocess.run(['php', '-n', '-d', 'date.timezone=UTC', '-r', BRANCHES, '--', web_php],
                         capture_output=True, text=True, encoding='utf-8')
    if run.returncode:
        sys.exit(f'{web_php}/include/branches.inc: {run.stderr.strip() or run.stdout.strip()}')
    try:
        branches = json.loads(run.stdout)
    except json.JSONDecodeError as err:
        sys.exit(f'{web_php}/include/branches.inc: {err}')
    ranges = nextcloud_ranges()
    versions = {}
    for entry in branches:
        branch = entry.get('branch') if isinstance(entry, dict) else None
        if not re.fullmatch(r'\d+\.\d+', branch or ''):
            sys.exit(f'{web_php}: bad branch: {branch!r}')
        php = tuple(int(n) for n in branch.split('.'))
        version = {
            'release': epoch(entry.get('initial_release'), f'{branch} initial_release'),
            'active': epoch(entry.get('active_support_end'), f'{branch} active_support_end'),
            'security': epoch(entry.get('security_support_end'), f'{branch} security_support_end'),
            'nextcloud': [major for major, (low, high) in sorted(ranges.items()) if low <= php < high],
        }
        version.update(extra.get(branch, {}))
        if 'api' not in version:
            header = fetch(PHP_SRC.format(branch=branch))
            api = API.search(header)
            if not api:
                sys.exit(f'php-src PHP-{branch}: no ZEND_MODULE_API_NO in Zend/zend_modules.h')
            version['api'] = api[1]
        versions[branch] = {key: value for key, value in version.items() if value is not None}
    if not versions:
        sys.exit(f'{web_php}: no branches')
    json.dump(versions, sys.stdout, indent=1, sort_keys=True, ensure_ascii=False)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
