#!/usr/bin/env python3
"""Build php/extensions.json, the PHP extensions that exist, from packages.sury.org and a hand-kept supplement.

usage: gen_php_extensions.py --extra <json> <built-in list> <distro json>... > extensions.json

The built-in list holds a line "<minor> <extension>" for every extension "phpX.Y -n -m" prints. The distro files are
dist/debian.json and dist/ubuntu.json of the data branch.

Every extension maps to the fields that apply to it:

  builtin      the PHP versions that have it compiled in
  description  a short text, from the supplement or else from the package if that contains no other extension
  packages     {<minor>: <package>}, the package phpX.Y-<package> that contains it, several separated by a space
  source       where to get the source of an extension no package contains, from the supplement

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
INDEX = 'https://packages.sury.org/php/dists/{series}/main/binary-amd64/Packages.gz'
MODULE = re.compile(r'usr/lib/php/\d{8}/([^/\s]+)\.so\s+(\S+)')
PACKAGE = re.compile(r'(?:.*/)?php(\d+\.\d+)-(.+)')
NAME = re.compile(r'[a-z0-9_]+')
FIELD = re.compile(r'^(Package|Description): (.*)$', re.MULTILINE)


def load(path):
    with open(path, 'r', encoding='utf-8') as fh:
        return json.load(fh)


def fetch(url, series):
    """A gzipped list of a distribution, None when the repository does not serve it."""
    url = url.format(series=series)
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


def read_texts(index, texts):
    """Add the short descriptions of a package index to texts: {(<minor>, <package>): {<text>, ...}}."""
    for stanza in index.split('\n\n'):
        fields = dict(FIELD.findall(stanza))
        package = PACKAGE.fullmatch(fields.get('Package', ''))
        if package and fields.get('Description'):
            texts.setdefault(package.groups(), set()).add(fields['Description'])


def package_text(name, packages, texts):
    """The description of the package that contains the extension, None if it describes others as well."""
    for minor in sorted(packages[name], key=minor_key, reverse=True):
        for package in sorted(packages[name][minor], reverse=True):
            # the text of php8.4-common or php8.4-xml says nothing about a single extension
            if sum(package in minors.get(minor, ()) for minors in packages.values()) > 1:
                return None
            # the distributions can hold different releases, the shorter text has no additions such as "(dummy)"
            if (minor, package) in texts:
                return min(texts[minor, package], key=lambda text: (len(text), text))
    return None


def main():
    args = sys.argv[1:]
    if len(args) < 4 or args[0] != '--extra':
        sys.exit(__doc__.strip().splitlines()[2])
    extra = load(args[1])

    packages = {}
    texts = {}
    served = []
    for series in supported_series(args[3:]):
        contents = fetch(CONTENTS, series)
        if contents is None:
            continue
        served.append(series)
        read_texts(fetch(INDEX, series) or '', texts)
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

    for name, fields in extra.items():
        if normalize(name) != name:
            sys.exit(f'{args[1]}: {name}: write it as {normalize(name)}')
        # a description alone does not make an extension exist, its last PHP version may be gone
        if 'source' not in fields and name not in packages and name not in builtin:
            print(f'{args[1]}: {name}: neither built in nor in a package, ignored', file=sys.stderr)

    result = {}
    for name in packages.keys() | builtin.keys() | {name for name in extra if 'source' in extra[name]}:
        entry = result[name] = {}
        if name in builtin:
            entry['builtin'] = sorted(builtin[name], key=minor_key)
        if name in packages:
            entry['packages'] = {minor: ' '.join(sorted(names)) for minor, names in packages[name].items()}
        entry.update(extra.get(name, {}))
        if 'description' not in entry and name in packages:
            text = package_text(name, packages, texts)
            if text:
                entry['description'] = text
    undescribed = sorted(name for name in result if 'description' not in result[name])
    if undescribed:
        print(f'without a description: {" ".join(undescribed)}', file=sys.stderr)
    json.dump(result, sys.stdout, indent=1, sort_keys=True, ensure_ascii=False)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
