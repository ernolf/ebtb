#!/usr/bin/env python3
"""Build php.net/ini_directives.json from checkouts of php/doc-en and php/doc-extensions.

usage: gen_ini_directives.py [--extra <json>] <doc dir>... > ini_directives.json

Every DocBook table whose header names the columns Name, Default and Changeable is read, which covers
appendices/ini.list.xml, appendices/ini.core.xml and the ini.xml of every extension; the PECL
extensions are documented in php/doc-extensions. The result maps each directive to
{"default": ..., "changelog": ...}. A directive found in an earlier doc dir wins over a later one.
Entries of the extra file, for extensions neither repository documents, are added last and win.
"""

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

XML_PREDEFINED = {'amp', 'lt', 'gt', 'quot', 'apos'}
ENTITY_REF = re.compile(r'&([A-Za-z][A-Za-z0-9._-]*);')
DTD_ENTITY = re.compile(r'<!ENTITY\s+([A-Za-z][A-Za-z0-9._-]*)\s+(["\'])(.*?)\2\s*>', re.S)
# where a directive appears more than once, the first source here wins: the inline rows of ini.list.xml
# lag behind the ini.xml of the extensions (deprecations of assert.* are only there), function pages come last
PRIORITY = (r'^reference/[^/]+/ini\.xml$', r'^appendices/ini\.core\.xml$', r'^appendices/ini\.list\.xml$')


def rank(rel):
    return next((i for i, p in enumerate(PRIORITY) if re.match(p, rel)), len(PRIORITY))


def local(tag):
    return tag.rsplit('}', 1)[-1]


def load_entities(doc):
    entities = {}
    for ent in sorted(doc.glob('**/*.ent')):
        text = ent.read_text(encoding='utf-8')
        if '<entities' in text:
            # XML entity files: <entity name="x">content</entity>, the content may hold markup
            for m in re.finditer(r'<entity\s+name="([^"]+)"\s*>(.*?)</entity>', text, re.S):
                entities.setdefault(m.group(1), m.group(2))
            for m in re.finditer(r'<entity\s+name="([^"]+)"\s*/>', text):
                entities.setdefault(m.group(1), '')
        for m in DTD_ENTITY.finditer(text):
            entities.setdefault(m.group(1), m.group(3))
    return entities


def expand(text, entities, depth=0):
    def repl(m):
        name = m.group(1)
        if name in XML_PREDEFINED:
            return m.group(0)
        if name in entities and depth < 8:
            return expand(entities[name], entities, depth + 1)
        # an entity defined outside php/doc-en (doc-base, the build) is kept as its name
        return name
    return ENTITY_REF.sub(repl, text)


def cell_text(entry):
    return re.sub(r'\s+', ' ', ''.join(entry.itertext())).strip()


def norm_default(v):
    v = v.replace('"', '')
    v = re.sub(r' \*', '', v)
    v = re.sub(r'\s+', ' ', v).strip()
    v = re.sub(r' is used as default\.?$', '', v)
    v = re.sub(r'\.$', '', v)
    v = v.replace('.;/path', '.:/path')
    if v.lower() == 'null':
        v = 'NULL'
    return v


def norm_changelog(v):
    v = v.replace('"', '')
    v = re.sub(r'\s+', ' ', v).strip()
    return re.sub(r'\.$', '', v)


def tables_of(path, entities):
    raw = path.read_text(encoding='utf-8')
    # without the DTD of the build, undeclared entities would stop the parser, so they are expanded first
    root = ET.fromstring(expand(raw, entities))
    for table in root.iter():
        if local(table.tag) not in ('table', 'informaltable'):
            continue
        head = next((e for e in table.iter() if local(e.tag) == 'thead'), None)
        body = next((e for e in table.iter() if local(e.tag) == 'tbody'), None)
        if head is None or body is None:
            continue
        hrow = next((e for e in head.iter() if local(e.tag) == 'row'), None)
        if hrow is None:
            continue
        cols = [cell_text(e) for e in hrow if local(e.tag) == 'entry']
        # the Changeable column marks an ini table, other tables with Name and Default (yaf appconfig,
        # function pages) describe something else
        if not {'Name', 'Default', 'Changeable'} <= set(cols):
            continue
        yield cols, [r for r in body if local(r.tag) == 'row']


def collect(docs):
    entities = {}
    # doc-extensions uses entities defined only in doc-en, so all repositories share one table
    for doc in docs:
        for name, value in load_entities(doc).items():
            entities.setdefault(name, value)
    files = []
    for doc in docs:
        found = sorted(p for p in doc.glob('**/*.xml') if '&Default;' in p.read_text(encoding='utf-8'))
        found.sort(key=lambda p: rank(p.relative_to(doc).as_posix()))
        files += [(doc, p) for p in found]
    result = {}
    for doc, path in files:
        rel = f'{doc.name}/{path.relative_to(doc).as_posix()}'
        try:
            tables = list(tables_of(path, entities))
        except ET.ParseError as e:
            print(f'skip {rel}: {e}', file=sys.stderr)
            continue
        for cols, rows in tables:
            for row in rows:
                cells = [cell_text(e) for e in row if local(e.tag) == 'entry']
                if len(cells) != len(cols):
                    continue
                c = dict(zip(cols, cells))
                name = c['Name']
                # a trailing .* stands for a family of directives such as pdo.dsn.<name>
                if not re.match(r'^[A-Za-z][A-Za-z0-9_.-]*(\.\*)?$', name):
                    continue
                item = {'default': norm_default(c['Default']), 'changelog': norm_changelog(c.get('Changelog', ''))}
                if name in result:
                    if result[name] != item:
                        print(f'{rel}: {name} differs, kept {result[name]}, dropped {item}', file=sys.stderr)
                    continue
                result[name] = item
    return result


def main():
    args = sys.argv[1:]
    extra = None
    if args[:1] == ['--extra'] and len(args) > 1:
        extra, args = args[1], args[2:]
    if not args:
        sys.exit(__doc__)
    result = collect([Path(a) for a in args])
    if not result:
        sys.exit('no ini directives found')
    if extra:
        with open(extra, 'r', encoding='utf-8') as f:
            result.update(json.load(f))
    sys.stdout.reconfigure(encoding='utf-8')
    json.dump(dict(sorted(result.items())), sys.stdout, ensure_ascii=False, indent=1)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
