#!/usr/bin/env python3
"""Bring PHP[vregex] and PHP[vextglob] of modules/binaries in line with php/versions.json.

usage: gen_php_vregex.py <versions.json> <modules/binaries>

Every branch of versions.json from 5.6 on, the oldest that sury builds, is supported. The file is only rewritten
when the versions the regex matches change or PHP[vextglob] does not match PHP[vregex]. The commit subject is
printed to stdout, nothing when the file stays as it is.
"""
import json
import re
import sys

OLDEST = (5, 6)
VREGEX = re.compile(r"^PHP\[vregex\]='(.*)'$", re.M)
VEXTGLOB = re.compile(r"^PHP\[vextglob\]='(.*)'$", re.M)
# every version the old regex could cover, to see which ones it matches
DOMAIN = [(major, minor) for major in range(5, 20) for minor in range(100)]


def name(version):
    return f'{version[0]}.{version[1]}'


def vregex(versions):
    """One group without nested parentheses: callers take the version from \\1 and modules/php/alternatives
    inserts an alternative before the first ')'."""
    parts = []
    for major in sorted({v[0] for v in versions}):
        minors = sorted(v[1] for v in versions if v[0] == major)
        # versions with more than one digit first, a class only covers single digits
        parts += [rf'{major}\.{minor}' for minor in minors if minor > 9]
        single = ''.join(str(minor) for minor in minors if minor <= 9)
        if len(single) == 1:
            parts.append(rf'{major}\.{single}')
        elif single:
            parts.append(rf'{major}\.[{single}]')
    return '(' + '|'.join(parts) + ')'


def vextglob(regex):
    return '*@(' + '|'.join(f'*{part}*' for part in regex[1:-1].split('|')) + ')*'


def matched(regex):
    return {v for v in DOMAIN if re.fullmatch(regex, name(v))}


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__.strip().splitlines()[2])
    with open(sys.argv[1], 'r', encoding='utf-8') as fh:
        data = json.load(fh)
    versions = set()
    for branch in data:
        if not re.fullmatch(r'\d+\.\d+', branch):
            sys.exit(f'{sys.argv[1]}: bad branch: {branch!r}')
        version = tuple(int(n) for n in branch.split('.'))
        if version >= OLDEST:
            versions.add(version)
    if not versions:
        sys.exit(f'{sys.argv[1]}: no branch from {name(OLDEST)} on')
    with open(sys.argv[2], 'r', encoding='utf-8', newline='') as fh:
        source = fh.read()
    old_regex, old_glob = VREGEX.search(source), VEXTGLOB.search(source)
    if not old_regex or not old_glob:
        sys.exit(f'{sys.argv[2]}: no PHP[vregex] or PHP[vextglob] line')
    old = matched(old_regex[1])
    if old == versions and old_glob[1] == vextglob(old_regex[1]):
        return
    regex = vregex(versions)
    if matched(regex) != versions:
        sys.exit(f'generated {regex} does not match exactly {sorted(name(v) for v in versions)}')
    source = VREGEX.sub(lambda m: f"PHP[vregex]='{regex}'", source, count=1)
    source = VEXTGLOB.sub(lambda m: f"PHP[vextglob]='{vextglob(regex)}'", source, count=1)
    with open(sys.argv[2], 'w', encoding='utf-8', newline='') as fh:
        fh.write(source)
    added = sorted(versions - old)
    if added:
        print('chore(versions): add support for ' + ', '.join(f'php{name(v)}' for v in added))
    else:
        print('chore(versions): update the supported php versions')


if __name__ == '__main__':
    main()
