#!/usr/bin/env python3
"""Build php/extensions.json, the PHP extensions that exist, from packages.sury.org and a hand-kept supplement.

usage: gen_php_extensions.py --extra <json> <built-in list> <distro json>... > extensions.json

The built-in list holds a line "<minor> <extension>" for every extension "phpX.Y -n -m" prints. The distro files are
dist/debian.json and dist/ubuntu.json of the data branch.

Every extension maps to the fields that apply to it:

  builtin   the PHP versions that have it compiled in
  packages  {<minor>: <package>}, the package phpX.Y-<package> that contains it, several separated by a space
  source    where to get the source of an extension no package contains, from the supplement

The names are the ones loaded_exts_ of modules/php/extensions prints: lower case, "Zend OPcache" is opcache.
"""
import datetime
import gzip
import json
import re
import sys
import urllib.error
import urllib.request

CONTENTS = 'https://packages.sury.org/php/dists/{series}/main/Contents-amd64.gz'
MODULE = re.compile(r'usr/lib/php/\d{8}/([^/\s]+)\.so\s+(\S+)')
PACKAGE = re.compile(r'(?:.*/)?php(\d+\.\d+)-(.+)')
NAME = re.compile(r'[a-z0-9_]+')


def load(path):
    with open(path, 'r', encoding='utf-8') as fh:
        return json.load(fh)


def fetch_contents(series):
    """The file list of a distribution, None when the repository does not serve it."""
    url = CONTENTS.format(series=series)
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            return gzip.decompress(response.read()).decode('utf-8')
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return None
        sys.exit(f'{url}: {err}')
    except (urllib.error.URLError, OSError, EOFError, UnicodeDecodeError) as err:
        sys.exit(f'{url}: {err}')


def supported_series(paths):
    """Series with any kind of support left, the repository keeps serving some after their regular end of life."""
    now = datetime.datetime.now(datetime.timezone.utc).timestamp()
    return sorted(series for path in paths for series, release in load(path).items()
                  if max((date for key, date in release.items() if key.startswith('eol')), default=0) > now)


def normalize(name):
    # libvirt-php.so is the only file not named after its extension
    name = name.lower().removeprefix('zend ').removesuffix('-php')
    if not NAME.fullmatch(name):
        sys.exit(f'unexpected extension name: {name!r}')
    return name


def minor_key(minor):
    return tuple(int(n) for n in minor.split('.'))


def main():
    args = sys.argv[1:]
    if len(args) < 4 or args[0] != '--extra':
        sys.exit(__doc__.strip().splitlines()[2])
    extra = load(args[1])

    packages = {}
    served = []
    for series in supported_series(args[3:]):
        contents = fetch_contents(series)
        if contents is None:
            continue
        served.append(series)
        for line in contents.splitlines():
            module = MODULE.fullmatch(line.rstrip())
            if not module:
                continue
            for entry in module[2].split(','):
                package = PACKAGE.fullmatch(entry)
                if package and not package[2].endswith('-dbgsym'):
                    minors = packages.setdefault(normalize(module[1]), {})
                    minors.setdefault(package[1], set()).add(package[2])
    if not packages:
        sys.exit('packages.sury.org: no extensions found')
    print(f'series: {" ".join(served)}', file=sys.stderr)

    builtin = {}
    with open(args[2], 'r', encoding='utf-8') as fh:
        for line in fh:
            minor, name = line.strip().split(' ', 1)
            builtin.setdefault(normalize(name), set()).add(minor)

    # without the built-in ones of a version, json or openssl would look like extensions it does not have
    missing = {m for minors in packages.values() for m in minors} ^ {m for minors in builtin.values() for m in minors}
    if missing:
        sys.exit(f'only in one of packages and built-in list: {" ".join(sorted(missing, key=minor_key))}')

    result = {}
    for name in packages.keys() | builtin.keys() | extra.keys():
        entry = result[name] = {}
        if name in builtin:
            entry['builtin'] = sorted(builtin[name], key=minor_key)
        if name in packages:
            entry['packages'] = {minor: ' '.join(sorted(names)) for minor, names in packages[name].items()}
        if name in extra:
            if normalize(name) != name:
                sys.exit(f'{args[1]}: {name}: write it as {normalize(name)}')
            entry['source'] = extra[name]['source']
    json.dump(result, sys.stdout, indent=1, sort_keys=True, ensure_ascii=False)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
