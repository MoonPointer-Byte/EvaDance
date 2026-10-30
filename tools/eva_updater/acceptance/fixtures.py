"""Render reviewed source declarations into CREATE-only, synthetic-test schema files.

Never execute project migration files. Declaration variants remain explicit for review.
"""
from __future__ import annotations
import re
from pathlib import Path
from .audit import catalog
from ..common import UpdateError, write_json, sha256


def render_schema(root: Path):
    scanned = catalog(root)
    tables = scanned['tables']
    pending = dict(tables); output = []; variants = {}
    while pending:
        emitted = False
        for name, table in list(pending.items()):
            refs = set(re.findall(r'REFERENCES\s+`?(\w+)', ' '.join(table['constraints']), re.I)) - {name}
            if refs & set(pending): continue
            if not re.fullmatch(r'\w+', name) or not table['create_sql']:
                raise UpdateError('无法从已审查的声明生成测试 CREATE 表')
            declarations = []
            for column, values in table['columns'].items():
                declaration = values[0]  # First source declaration; alternatives retained, not silently migrated.
                if len(values) > 1: variants[f'{name}.{column}'] = values
                if '<dynamic>' in declaration or ';' in declaration:
                    raise UpdateError('动态测试列需人工审查')
                declarations.append(f'`{column}` {declaration}')
            declarations.extend(table['constraints'])
            output.append(f'CREATE TABLE `{name}` (\n  ' + ',\n  '.join(declarations)
                          + '\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;')
            del pending[name]; emitted = True
        if not emitted:
            raise UpdateError('测试表外键依赖成环或缺失，需要人工审查；未关闭外键检查')
    return output, variants


def prepare_schema(root: Path, output: Path):
    statements, variants = render_schema(root)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text('-- 仅供独立 MySQL 构造数据；不是生产迁移脚本。禁止用于公司数据库。\n'
                      + '\n\n'.join(statements) + '\n', encoding='utf-8')
    write_json(output.with_suffix('.review.json'), {'tables': len(statements), 'sha256': sha256(output),
                'alternate_declarations': variants, 'executed': False,
                'notes': '来源声明并集、首个声明优先；不是生产 schema 副本，必须核对管理员批准的结构。'}, 0o644)
    return statements
