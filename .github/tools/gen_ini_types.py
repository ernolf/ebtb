#!/usr/bin/env python3
"""Build php-src/ini_types.json from source trees of php-src, one per PHP minor version.

usage: gen_ini_types.py <minor>=<php-src dir>... > ini_types.json

The type of a directive is how PHP turns the configured text into the value it uses, read from the
on_modify handler of its PHP_INI_ENTRY / STD_PHP_INI_ENTRY / ..._BOOLEAN declaration, or, for an
entry without a handler, from the accessor that reads it (INI_INT, zend_ini_long_literal, ...):

  bool      zend_ini_parse_bool: "1", "on", "yes", "true" (any case) are true, any other text is atoi() != 0
  quantity  zend_ini_parse_quantity (PHP 8.2+): digits with an optional k/m/g suffix; text without leading
            digits warns "Invalid quantity ... interpreting as 0"
  integer   zend_atol, atoi, strtol and the like: leading digits are used, text without them is 0, no warning
  real      zend_strtod and the like: same for a floating point number
  numeric   is_numeric_string: text that is not a number is rejected with a warning, the value stays as it was
  string    the text is stored as it is
  custom    the handler compares the value with the words in keywords first; parsers lists what it
            does with any other value
  mixed     the handler and its helpers use more than one of the parsers above; parsers lists them
  unknown   neither the handler nor a reader of the value shows how the text is used

The INI scanner (Zend/zend_ini_scanner.l) turns the unquoted words true, on, yes into "1" and
false, off, no, none, null into "" before any handler sees them; quoted they stay text. The type
therefore tells whether a quoted word is understood (bool, custom with that keyword, string) or
becomes 0 (quantity: with a warning, integer, real: silently).

Besides type, a record holds handler (the on_modify handler, NULL for none, or the cfg_get_* reader
of a directive without an INI entry), src (the file that declares it), keywords and parsers where they
apply, and cli: the value sapi/cli/php_cli.c forces in HARDCODED_INI, which php.ini cannot change.

The result maps each directive to {<minor>: record, ...}, listing a minor only where the record
differs from the one before; a directive that no longer exists gets {"type": null}.
"""

import json
import re
import sys
from pathlib import Path

SKIP_DIRS = ('/tests/', '/ext/zend_test/', '/ext/dl_test/', '/ext/skeleton/')
ENTRY_MACRO = re.compile(r'\b((?:STD_)?(?:PHP|ZEND)_INI_(?:ENTRY[0-9]?(?:_EX)?|BOOLEAN))\s*\(')
MH_DEF = re.compile(r'\b(?:PHP|ZEND)_INI_MH\s*\(\s*(\w+)\s*\)\s*\{')
FUNC_DEF = re.compile(r'^[A-Za-z_][\w \t\*]*?\b(\w+)\s*\(([^;{}()]|\([^()]*\))*\)\s*\{', re.M)
CALL = re.compile(r'\b([A-Za-z_]\w*)\s*\(')
PARSERS = (
    ('numeric', re.compile(r'\bis_numeric_string(?:_ex)?\s*\(')),
    ('quantity', re.compile(r'\bzend_ini_parse_u?quantity\w*\s*\(')),
    ('bool', re.compile(r'\bzend_ini_parse_bool\s*\(')),
    ('integer', re.compile(r'\b(?:zend_atol|zend_atoi|ZEND_ATOL|atoi|atol|ZEND_STRTOL|ZEND_STRTOUL|ZEND_STRTOL_PTR|strtol|strtoul|strtoll|zend_ini_long)\s*\(')),
    ('real', re.compile(r'\b(?:zend_strtod|atof|strtod)\s*\(')),
)
KEYWORD = re.compile(r'\b(?:str(?:n)?(?:case)?cmp|zend_string_equals_literal(?:_ci)?|zend_binary_strcasecmp|zend_binary_strncasecmp)\s*\(([^;]*?)"([^"\\]*)"')
BOOL_WORDS = {'on', 'yes', 'true'}
STRING_HANDLERS = re.compile(r'^OnUpdateStr(?:ing)?(?:Unempty|NotEmpty)?$')
ACCESSOR = re.compile(
    r'\b(INI_INT|INI_BOOL|INI_STR|INI_FLT|INI_ORIG_INT|INI_ORIG_BOOL|INI_ORIG_STR|INI_ORIG_FLT|'
    r'zend_ini_long_literal|zend_ini_bool_literal|zend_ini_str_literal|zend_ini_string_literal|zend_ini_double_literal|'
    r'zend_ini_long|zend_ini_double|zend_ini_str|zend_ini_string|zend_ini_string_ex)\s*\(\s*"([^"]+)"')


TOKEN = re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|/\*.*?\*/|//[^\n]*', re.S)


def strip_comments(src):
    def keep(m):
        t = m.group(0)
        if t.startswith('/*'):
            return '\n' * t.count('\n') or ' '
        return '' if t.startswith('//') else t
    return TOKEN.sub(keep, src)


def block(src, start):
    """Text from the '{' at start to its matching '}'.

    Braces in #else and #elif branches are not counted: both branches of a conditional often open
    the same block, as in "#ifndef ZEND_WIN32 ... {  #else ... {  #endif".
    """
    depth, i, n = 0, start, len(src)
    cond = []
    while i < n:
        c = src[i]
        if c == '#' and src[src.rfind('\n', 0, i) + 1:i].strip() == '':
            word = re.match(r'#\s*(\w+)', src[i:])
            word = word.group(1) if word else ''
            if word.startswith('if'):
                cond.append(False)
            elif word in ('else', 'elif') and cond:
                cond[-1] = True
            elif word == 'endif' and cond:
                cond.pop()
            j = src.find('\n', i)
            i = n if j < 0 else j
            continue
        if any(cond):
            i += 1
            continue
        if c in '"\'':
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == '\\' else 1
            i = j + 1
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
        i += 1
    return src[start:]


def args_of(src, start):
    """Top level arguments of the call whose '(' is at start."""
    args, depth, cur, i, n = [], 0, [], start, len(src)
    while i < n:
        c = src[i]
        if c in '"\'':
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == '\\' else 1
            cur.append(src[i:j + 1])
            i = j + 1
            continue
        if c == '(':
            depth += 1
            if depth > 1:
                cur.append(c)
        elif c == ')':
            depth -= 1
            if depth == 0:
                args.append(''.join(cur).strip())
                return args
            cur.append(c)
        elif c == ',' and depth == 1:
            args.append(''.join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    return args


def scan(root):
    files = {}
    for p in sorted(root.rglob('*')):
        # .re: re2c sources such as ext/standard/url_scanner_ex.re declare INI entries too
        if p.suffix not in ('.c', '.h', '.re') or not p.is_file():
            continue
        rel = '/' + p.relative_to(root).as_posix()
        if any(d in rel for d in SKIP_DIRS):
            continue
        files[rel[1:]] = strip_comments(p.read_text(encoding='utf-8', errors='surrogateescape'))
    handlers, funcs, entries, uses, cfg = {}, {}, {}, {}, {}
    # some entries are declared with a macro for the name, e.g. LOCALE_INI_NAME
    defines = {}
    for src in files.values():
        for m in re.finditer(r'^\s*#\s*define\s+(\w+)\s+"([^"]+)"\s*$', src, re.M):
            defines.setdefault(m.group(1), m.group(2))
    for rel, src in files.items():
        # handlers and helpers are often static, so the same name can exist in several files
        for m in FUNC_DEF.finditer(src):
            funcs.setdefault(m.group(1), {})[rel] = (src, m.end() - 1)
        for m in MH_DEF.finditer(src):
            handlers.setdefault(m.group(1), {})[rel] = block(src, m.end() - 1)
        for m in ENTRY_MACRO.finditer(src):
            line_start = src.rfind('\n', 0, m.start()) + 1
            if src[line_start:m.start()].lstrip().startswith('#'):
                continue
            a = args_of(src, m.end() - 1)
            if len(a) < 4:
                continue
            if re.fullmatch(r'"[^"]+"', a[0]):
                name = a[0][1:-1]
            elif a[0] in defines:
                name = defines[a[0]]
            else:
                continue
            entries.setdefault(name, (a[3], rel, m.group(1)))
        for m in ACCESSOR.finditer(src):
            uses.setdefault(m.group(2), set()).add(m.group(1))
        # directives without an INI entry, read from the parsed configuration only
        for m in re.finditer(r'\bcfg_get_(long|double|string|entry)\s*\(\s*"([^"]+)"', src):
            cfg.setdefault(m.group(2), (m.group(1), rel))
    return files, handlers, funcs, entries, uses, cfg


def bool_accessor_is_int(files):
    h = files.get('Zend/zend_ini.h', '')
    m = re.search(r'#define\s+INI_BOOL\s*\(name\)\s*(.*)', h)
    return bool(m and 'INI_INT' in m.group(1))


def pick(defs, rel):
    """The definition in the file rel, else the only one; None when the name is ambiguous."""
    if not defs:
        return None
    if rel in defs:
        return rel, defs[rel]
    return next(iter(defs.items())) if len(defs) == 1 else None


def body_of(found):
    """Resolve a function found by pick(); its body is cut out only when it is needed."""
    if found is None or isinstance(found[1], str):
        return found
    src, start = found[1]
    return found[0], block(src, start)


def analyse_handler(name, rel, handlers, funcs, seen=None, depth=0):
    """Parsers and keywords used by a handler, following calls into other handlers and into helpers."""
    seen = set() if seen is None else seen
    found = pick(handlers.get(name), rel)
    if found is None or (name, found[0]) in seen or depth > 4:
        return set(), set(), set()
    seen.add((name, found[0]))
    return analyse_body(found[1], found[0], handlers, funcs, seen, depth)


def analyse_body(body, rel, handlers, funcs, seen, depth):
    parsers = {t for t, rx in PARSERS if rx.search(body)}
    # a comparison with the SAPI name or a URL scheme is no value the directive accepts
    keywords = {k.lower() for pre, k in KEYWORD.findall(body)
                if re.fullmatch(r'[\w.:-]+', k) and 'sapi_module' not in pre and '://' not in k}
    keywords |= {k.lower() for k in re.findall(r'\bzend_string_equals_ci\s*\([^;]*?ZSTR_KNOWN\s*\(\s*ZEND_STR_(\w+)', body)}
    delegates = set()
    for m in CALL.finditer(body):
        callee = m.group(1)
        # the parsers themselves are the result, their bodies would only add the primitives they use
        if any(rx.match(callee + '(') for _, rx in PARSERS):
            continue
        if callee in handlers:
            if callee == 'OnUpdateBool':
                parsers.add('bool')
            elif STRING_HANDLERS.match(callee):
                delegates.add('string')
            p, k, d = analyse_handler(callee, rel, handlers, funcs, seen, depth + 1)
        elif callee in funcs and depth < 4:
            found = body_of(pick(funcs[callee], rel))
            if found is None or (callee, found[0]) in seen:
                continue
            # a helper in another file counts only when it gets the configured value
            if found[0] != rel and 'new_value' not in ' '.join(args_of(body, m.end() - 1)):
                continue
            seen.add((callee, found[0]))
            p, k, d = analyse_body(found[1], found[0], handlers, funcs, seen, depth + 1)
        else:
            continue
        parsers |= p
        keywords |= k
        delegates |= d
    return parsers, keywords, delegates


def classify(files, handlers, funcs, entries, uses, cfg):
    int_bool = bool_accessor_is_int(files)
    cli = {}
    m = re.search(r'HARDCODED_INI\s*\[\]\s*=\s*((?:\s*"[^"]*")+)\s*;', files.get('sapi/cli/php_cli.c', ''))
    if m:
        for line in ''.join(re.findall(r'"([^"]*)"', m.group(1))).split('\\n'):
            if '=' in line:
                k, v = line.split('=', 1)
                cli[k.strip()] = v.strip()
    out = {}
    for name, (handler, rel, macro) in entries.items():
        rec = {'type': None, 'handler': handler, 'src': rel}
        if handler == 'NULL':
            kinds = set()
            for acc in uses.get(name, ()):
                if 'BOOL' in acc.upper():
                    kinds.add('integer' if (acc.startswith('INI_') and int_bool) else 'bool')
                elif 'INT' in acc or 'long' in acc:
                    kinds.add('integer')
                elif 'FLT' in acc or 'double' in acc:
                    kinds.add('real')
                else:
                    kinds.add('string')
            # no reader found: say so instead of guessing, a wrong type would trigger a wrong advice
            rec['type'] = kinds.pop() if len(kinds) == 1 else ('mixed' if kinds else 'unknown')
            if len(kinds) > 1:
                rec['parsers'] = sorted(kinds)
        elif handler == 'OnUpdateBool':
            rec['type'] = 'bool'
        elif STRING_HANDLERS.match(handler):
            rec['type'] = 'string'
        else:
            parsers, keywords, delegates = analyse_handler(handler, rel, handlers, funcs)
            if keywords and keywords <= BOOL_WORDS and parsers <= {'bool', 'integer'}:
                # before PHP 7.3 OnUpdateBool and its copies compared "on", "yes", "true" themselves
                keywords, parsers = set(), {'bool'}
            if 'numeric' in parsers and parsers & {'integer', 'quantity', 'real'}:
                # is_numeric_string rejects anything but a number before the number is parsed;
                # without a number parser it is a test against numbers, as for session.name
                rec['type'] = 'numeric'
            elif 'numeric' in parsers:
                parsers.discard('numeric')
            elif 'quantity' in parsers and parsers <= {'integer', 'quantity'}:
                # a range check with strtol next to zend_ini_parse_quantity_warn: the warning decides
                parsers = {'quantity'}
            if rec['type']:
                pass
            elif handler not in handlers or keywords:
                # words the handler compares the value with decide before any parser does
                rec['type'] = 'custom'
            elif len(parsers) == 1:
                rec['type'] = next(iter(parsers))
            elif parsers:
                rec['type'] = 'mixed'
            else:
                rec['type'] = 'string' if delegates == {'string'} else 'unknown'
            if parsers and rec['type'] != next(iter(parsers), None) or len(parsers) > 1:
                rec['parsers'] = sorted(parsers)
            if keywords:
                rec['keywords'] = sorted(keywords)
        if name in cli:
            rec['cli'] = cli[name]
        out[name] = rec
    for name, (kind, rel) in cfg.items():
        if name not in out:
            # cfg_get_long uses zval_get_long, cfg_get_double zval_get_double on the configured text
            out[name] = {'type': {'long': 'integer', 'double': 'real'}.get(kind, 'string'),
                         'handler': f'cfg_get_{kind}', 'src': rel}
    return out


def vkey(v):
    return tuple(int(x) for x in v.split('.'))


def main():
    args = sys.argv[1:]
    trees = sorted((a.split('=', 1) for a in args), key=lambda x: vkey(x[0]))
    if not trees:
        sys.exit(__doc__)
    per_version = {}
    for minor, path in trees:
        per_version[minor] = classify(*scan(Path(path)))
        print(f'{minor}: {len(per_version[minor])} directives', file=sys.stderr)
    names = sorted(set().union(*per_version.values()))
    result = {}
    for name in names:
        hist, prev = {}, None
        for minor, _ in trees:
            rec = per_version[minor].get(name)
            if rec is None:
                rec = {'type': None} if prev is not None else None
            if rec is not None and rec != prev:
                hist[minor] = rec
            prev = rec
        result[name] = hist
    if not result.get('output_buffering'):
        sys.exit('output_buffering not found, the sources are incomplete')
    sys.stdout.reconfigure(encoding='utf-8')
    json.dump(result, sys.stdout, ensure_ascii=False, indent=1, sort_keys=True)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
