#!/usr/bin/env python3
"""Bring the key sury_pk of modules/php/sury_pk up to a fetched Sury key.

usage: update_sury_pk.py <module> <key.asc>

Keys are compared like sury_pk_identity_ does on the hosts: fingerprints, creation and expiry of the primary key,
the subkeys and the uids, so a prolonged key counts as changed although its fingerprint stays. On a change the old
keys rotate like logrotate does: the former sury_pk becomes sury_pk_old_1 and every sury_pk_old_N becomes
sury_pk_old_N+1, whether the fingerprint is new or the key was only prolonged. Hosts then recognise a sources file
that still holds the former key as old, also without network.
The module is rewritten in place and the text of the pull request goes to stdout; an unchanged key leaves the module
untouched and prints nothing.
"""
import datetime
import re
import subprocess
import sys

FUNC = re.compile(
    r'(?P<comment>(?:^# [^\n]*\n)*)^(?P<name>sury_pk(?:_old_(?P<n>\d+))?)\(\)\{\n'
    r'    \$\{X\[cat\]\} << PUBLIC_KEY_ASC\n(?P<body>.*?)\nPUBLIC_KEY_ASC\n\}\n',
    re.M | re.S)
ARMOR_BEGIN = '-----BEGIN PGP PUBLIC KEY BLOCK-----'
ARMOR_END = '-----END PGP PUBLIC KEY BLOCK-----'


def die(msg):
    sys.exit('update_sury_pk.py: ' + msg)


def armor_body(text):
    """the armor without its BEGIN/END lines and headers: the form the module embeds"""
    lines = text.strip().splitlines()
    if not lines or lines[0] != ARMOR_BEGIN or lines[-1] != ARMOR_END:
        die('the key is no ASCII armored public key block')
    body = lines[1:-1]
    # armor headers (Comment:, Version:) end with the first empty line
    if '' in body:
        body = body[body.index('') + 1:]
    return '\n'.join(body)


def listing(body):
    armor = '\n'.join((ARMOR_BEGIN, '', body, ARMOR_END, ''))
    run = subprocess.run(['gpg', '--batch', '--with-colons', '--show-keys'], input=armor,
                         capture_output=True, text=True, encoding='utf-8')
    if run.returncode:
        die('gpg cannot read a key: ' + run.stderr.strip())
    return [line.split(':') for line in run.stdout.splitlines()]


def identity(body):
    return [(f[0], f[3], f[4], f[5], f[6], f[9]) for f in listing(body) if f[0] in ('pub', 'sub', 'fpr', 'uid')]


def summary(body):
    rows = listing(body)
    pub = next(f for f in rows if f[0] == 'pub')
    fpr = next(f[9] for f in rows if f[0] == 'fpr')
    expiry = datetime.datetime.fromtimestamp(int(pub[6]), datetime.timezone.utc).date() if pub[6] else None
    return fpr, expiry


def main():
    if len(sys.argv) != 3:
        die('usage: update_sury_pk.py <module> <key.asc>')
    with open(sys.argv[1], 'r', encoding='utf-8', newline='') as f:
        module = f.read()
    with open(sys.argv[2], 'r', encoding='utf-8') as f:
        new = armor_body(f.read())

    funcs = {m['name']: m for m in FUNC.finditer(module)}
    if 'sury_pk' not in funcs:
        die('no function sury_pk in ' + sys.argv[1])
    olds = [m for m in funcs.values() if m['n']]
    if not olds:
        die('no function sury_pk_old_N in ' + sys.argv[1])
    current = funcs['sury_pk']['body']

    new_id = identity(new)
    if new_id == identity(current):
        return
    for m in olds:
        if new_id == identity(m['body']):
            die('the fetched key is %s, a key the module lists as old' % m['name'])

    cur_fpr, cur_expiry = summary(current)
    new_fpr, new_expiry = summary(new)
    prolonged = cur_fpr == new_fpr
    name = 'sury_pk_old_1'
    today = datetime.datetime.now(datetime.timezone.utc).date()

    # rotate like logrotate: every sury_pk_old_N, in names and comments, becomes sury_pk_old_N+1
    cur = funcs['sury_pk']
    head = module[:cur.start('body')] + new + module[cur.end('body'):cur.end()]
    tail = re.sub(r'\bsury_pk_old_(\d+)\b', lambda m: 'sury_pk_old_%d' % (int(m[1]) + 1), module[cur.end():])
    kept = '\n# former key of packages.sury.org, until %s, %s\n%s(){\n    ${X[cat]} << PUBLIC_KEY_ASC\n%s\nPUBLIC_KEY_ASC\n}\n' % (
        today, 'then prolonged' if prolonged else 'then replaced by a new key', name, current)
    module = head + kept + tail

    with open(sys.argv[1], 'w', encoding='utf-8', newline='') as f:
        f.write(module)

    if prolonged:
        what = 'Sury prolonged the key %s: it expires on %s instead of %s.' % (new_fpr, new_expiry, cur_expiry)
    else:
        what = 'Sury signs with a new key %s (expires %s), it replaces %s.' % (new_fpr, new_expiry or 'never', cur_fpr)
    print(what)
    print()
    print('The key of debsuryorg-archive-keyring.deb, verified on the InRelease files of packages.sury.org, '
          'differs from `sury_pk`. It becomes `sury_pk`, the former one is kept as `%s` and every older '
          '`sury_pk_old_N` moves up by one, so hosts recognise sources files that still hold it as old.' % name)
    print()
    print('After the merge the module has to be built and released (`make clean php/sury_pk && make sign-and-release-modules`).')


if __name__ == '__main__':
    main()
