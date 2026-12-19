#!/usr/bin/env python3
"""Convert a release table of distro-info-data (ubuntu.csv, debian.csv) to JSON.

usage: gen_distro_info.py <csv>

The result is keyed by series, the only column every row fills (Debian's sid has no version).
Dates become epochs of 00:00 UTC, the form the modules compare with the current time.
"""
import csv
import datetime
import json
import re
import sys

TEXT = ('version', 'codename', 'series')


def epoch(value, where):
    try:
        day = datetime.datetime.strptime(value, '%Y-%m-%d')
    except (TypeError, ValueError):
        sys.exit(f'{where}: no date: {value!r}')
    return int(day.replace(tzinfo=datetime.timezone.utc).timestamp())


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__.strip().splitlines()[2])
    releases = {}
    with open(sys.argv[1], 'r', encoding='utf-8', newline='') as fh:
        reader = csv.DictReader(fh)
        if not set(TEXT) <= set(reader.fieldnames or ()):
            sys.exit(f'{sys.argv[1]}: columns {", ".join(TEXT)} expected')
        for row in reader:
            where = f'{sys.argv[1]}:{reader.line_num}'
            series = row['series']
            if not re.fullmatch(r'[a-z][a-z-]*', series or ''):
                sys.exit(f'{where}: bad series: {series!r}')
            entry = {}
            version = row['version'] or ''
            # ubuntu.csv marks long term support releases in the version column only
            if version.endswith(' LTS'):
                version = version[:-4]
                entry['lts'] = True
            if version:
                entry['version'] = version
            if row['codename']:
                entry['codename'] = row['codename']
            for column, value in row.items():
                if column not in TEXT and value:
                    entry[column] = epoch(value, where)
            releases[series] = entry
    if not releases:
        sys.exit(f'{sys.argv[1]}: no releases')
    json.dump(releases, sys.stdout, indent=1, sort_keys=True, ensure_ascii=False)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
