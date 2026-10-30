from __future__ import annotations

import argparse
import ast
import json
import re
from pathlib import Path

from ..common import object_hash, sha256, write_json
from ..release import prepare_update

DDL = re.compile(r'\b(CREATE\s+(?:TABLE|(?:UNIQUE\s+)?INDEX|DATABASE)|ALTER\s+TABLE|DROP\s+(?:TABLE|DATABASE)|TRUNCATE(?:\s+TABLE)?)\b', re.I)


def split_parts(text, delimiter=','):
    result, start, depth, quote, escape = [], 0, 0, None, False
    for i, ch in enumerate(text):
        if quote:
            if escape:
                escape = False
            elif ch == '\\':
                escape = True
            elif ch == quote:
                quote = None
        elif ch in "'\"`":
            quote = ch
        elif ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        elif ch == delimiter and depth == 0:
            result.append(text[start:i].strip()); start = i + 1
    result.append(text[start:].strip())
    return [s for s in result if s]


def statements(text):
    # DDL supplied by reviewed source files; preserve quoted string content.
    lines = [line for line in text.splitlines() if not line.strip().startswith('--')]
    return split_parts('\n'.join(lines), ';')


def create_body(sql):
    match = re.search(r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?\s*\(', sql, re.I)
    if not match:
        return None
    start = match.end(); depth = 1; quote = None; escaped = False
    for index in range(start, len(sql)):
        ch = sql[index]
        if quote:
            if escaped: escaped = False
            elif ch == '\\': escaped = True
            elif ch == quote: quote = None
        elif ch in "'\"`": quote = ch
        elif ch == '(': depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0:
                return match[1], sql[start:index], sql[index + 1:].strip()
    return None


def normalize(value):
    return re.sub(r'\s+', ' ', value.strip()).replace('`', '')


def catalog(root: Path):
    records = []
    files = sorted([*(root / 'database').glob('*.sql'), *(root / 'backend').rglob('*.py')])
    for path in files:
        source = path.read_text(encoding='utf-8')
        relative = path.relative_to(root).as_posix()
        if path.suffix == '.sql':
            for value in statements(source):
                if DDL.search(value):
                    line = source[:source.find(value.splitlines()[0])].count('\n') + 1 if value else 1
                    records.append({'file': relative, 'line': line, 'sql': value, 'dynamic': False})
                    # SQL migration scripts embed ALTER in SET @sql/IF literals. Extract the quoted statement,
                    # rather than treating the trailing IF expression as part of a column declaration.
                    if re.match(r'\s*SET\b', value, re.I):
                        for match in re.finditer(r"'((?:''|[^'])*)'", value, re.S):
                            inner = match[1].replace("''", "'")
                            if re.match(r'\s*(?:ALTER|CREATE|DROP|TRUNCATE)\b', inner, re.I):
                                records.append({'file': relative, 'line': line, 'sql': inner,
                                                'dynamic': True, 'resolved_sql_literal': True})
            continue
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and DDL.search(node.value):
                records.append({'file': relative, 'line': node.lineno, 'sql': node.value.strip(), 'dynamic': False})
            elif isinstance(node, ast.JoinedStr):
                value = ''.join(n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else '<dynamic>' for n in node.values)
                if DDL.search(value):
                    records.append({'file': relative, 'line': node.lineno, 'sql': value.strip(), 'dynamic': True})
            # Video-review's ALTER table/column declarations live in tuples rather than SQL literals.
            elif isinstance(node, ast.Assign) and any(isinstance(n, ast.Name) and n.id == 'alters' for n in node.targets):
                try:
                    tuples = ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    continue
                for item in tuples:
                    if isinstance(item, tuple) and len(item) == 3:
                        table, column, declaration = item
                        if all(isinstance(v, str) for v in item):
                            records.append({'file': relative, 'line': node.lineno,
                                            'sql': f'ALTER TABLE {table} ADD COLUMN {column} {declaration}',
                                            'dynamic': True, 'resolved_tuple': True})
    tables = {}
    hazards = []
    unresolved = []
    for record in records:
        sql = record['sql']; body = create_body(sql) if re.match(r'\s*CREATE\s+TABLE\b', sql, re.I) else None
        if body:
            name, value, suffix = body
            table = tables.setdefault(name, {'columns': {}, 'constraints': [], 'sources': [], 'create_sql': []})
            table['sources'].append({'file': record['file'], 'line': record['line']})
            table['create_sql'].append(sql)
            for part in split_parts(value):
                if re.match(r'(PRIMARY\s+KEY|UNIQUE\b|KEY\b|INDEX\b|CONSTRAINT\b|FOREIGN\s+KEY|CHECK\b)', part, re.I):
                    item = normalize(part)
                    if item not in table['constraints']: table['constraints'].append(item)
                else:
                    match = re.match(r'`?(\w+)`?\s+(.+)', part, re.S)
                    if match:
                        definitions = table['columns'].setdefault(match[1], [])
                        definition = normalize(match[2])
                        if definition not in definitions: definitions.append(definition)
        alter = re.match(r'\s*ALTER\s+TABLE\s+`?(\w+)`?\s+ADD\s+COLUMN\s+`?(\w+)`?\s+(.+)', sql, re.I | re.S)
        if alter:
            table = tables.setdefault(alter[1], {'columns': {}, 'constraints': [], 'sources': [], 'create_sql': []})
            declaration = normalize(alter[3])
            declaration = re.sub(r'\s+(?:AFTER\s+\w+|FIRST)\s*$', '', declaration, flags=re.I)
            definitions = table['columns'].setdefault(alter[2], [])
            if declaration not in definitions: definitions.append(declaration)
        if re.search(r'\b(?:DROP|TRUNCATE|ALTER)\b', sql, re.I):
            hazards.append(record)
        if record['dynamic'] and '<dynamic>' in sql:
            unresolved.append(record)
    return {'tables': tables, 'ddl_records': records, 'hazards': hazards, 'unresolved_dynamic': unresolved}


def compare(old, new):
    result = {'added_tables': sorted(set(new['tables']) - set(old['tables'])),
              'removed_declarations': sorted(set(old['tables']) - set(new['tables'])), 'tables': {}}
    for name in sorted(set(old['tables']) | set(new['tables'])):
        before = old['tables'].get(name, {'columns': {}, 'constraints': []})
        after = new['tables'].get(name, {'columns': {}, 'constraints': []})
        changes = {
            'added_columns': sorted(set(after['columns']) - set(before['columns'])),
            'removed_columns': sorted(set(before['columns']) - set(after['columns'])),
            'changed_column_declarations': {n: {'old': before['columns'][n], 'new': after['columns'][n]}
                                            for n in sorted(set(before['columns']) & set(after['columns']))
                                            if set(before['columns'][n]) != set(after['columns'][n])},
            'added_constraints': sorted(set(after['constraints']) - set(before['constraints'])),
            'removed_constraints': sorted(set(before['constraints']) - set(after['constraints']))}
        result['tables'][name] = changes
    return result


def permission_constants(root):
    path = root / 'backend/auth/service.py'
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if isinstance(target, ast.Name) and target.id == 'PERMISSIONS':
                return [item[0] for item in ast.literal_eval(node.value)]
    return []


def run_audit(source: Path, legacy: Path, archive: Path, expected: str, output: Path):
    release = prepare_update(archive, expected_sha256=expected)
    try:
        before, frozen, current = catalog(legacy), catalog(release.package), catalog(source)
        old_permissions, new_permissions = permission_constants(legacy), permission_constants(release.package)
        source_drift = []
        for name, info in release.manifest['files'].items():
            path = source / name
            if path.is_file() and sha256(path) != info['sha256']:
                source_drift.append(name)
        result = {'archive_sha256': sha256(archive), 'release_fingerprint': release.fingerprint,
                  'build_id': release.manifest['build_id'], 'version': release.manifest['version'],
                  'extension_version': release.manifest['extension_version'], 'files': len(release.manifest['files']),
                  'old': before, 'release': frozen, 'current': current,
                  'difference': compare(before, frozen), 'source_drift': source_drift,
                  'permissions': {'added': sorted(set(new_permissions) - set(old_permissions)),
                                  'removed': sorted(set(old_permissions) - set(new_permissions))},
                  'report_directory': {'file': 'backend/plugins/tools_video_review/service.py',
                      'hardcoded_personal_path': '/Users/apple/Desktop/视频审核报告' in
                      (release.package / 'backend/plugins/tools_video_review/service.py').read_text()}}
        write_json(output, result, 0o644)
        return result
    finally:
        release.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument('--legacy', type=Path, required=True)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = run_audit(args.source.resolve(), args.legacy.resolve(), args.archive.resolve(), args.sha256, args.output)
    print(json.dumps({'added_tables': result['difference']['added_tables'], 'permissions': result['permissions'],
                      'report_directory': result['report_directory'], 'files': result['files']}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
