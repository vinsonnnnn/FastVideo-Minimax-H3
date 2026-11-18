"""Product versions and public release history; build hashes stay separate."""
import argparse
import datetime
import json
from pathlib import Path
import re


BASE = Path(__file__).parent


def read_manifest(base=BASE):
    product = json.loads((base / 'product-version.json').read_text())
    history = json.loads((base / 'release-notes.json').read_text())
    if product.get('product') != 'LichTV' or history.get('product') != 'LichTV':
        raise ValueError('Wrong product manifest')
    versions = []
    for release in history['releases']:
        if not re.fullmatch(r'\d+\.\d+\.\d+', release['version']):
            raise ValueError('Product versions must be major.minor.patch')
        datetime.date.fromisoformat(release['date'])
        if release['status'] not in ('draft', 'released'):
            raise ValueError('Invalid release status')
        for key in ('added', 'fixed', 'validation', 'limitations'):
            if not isinstance(release[key], list) or not all(isinstance(s, str) for s in release[key]):
                raise ValueError('Release notes must contain string lists')
        if release['status'] == 'released' and (not release['validation'] or not release['deployment']):
            raise ValueError('Released versions require validation and deployment records')
        versions.append(tuple(map(int, release['version'].split('.'))))
    if len(versions) != len(set(versions)) or versions != sorted(versions, reverse=True):
        raise ValueError('Release versions must be unique, newest first')
    current = next((r for r in history['releases'] if r['version'] == product['version']), None)
    if not current or current['status'] != product['status'] or current['date'] != product['released_at']:
        raise ValueError('Product version and release notes do not match')
    return product, history


def markdown(history):
    lines = ['# LichTV 更新日志', '', '本文件由 `studio_release.py render` 从产品发布清单生成。', '']
    for entry in history['releases']:
        lines += [f"## {entry['version']} — {entry['date']} · {entry['title']}", '',
                  '状态：' + ('已发布' if entry['status'] == 'released' else '开发中，尚未发布'), '']
        for key, title in [('added', '新增'), ('fixed', '修复'), ('validation', '验证结果'), ('limitations', '已知限制')]:
            lines += ['### ' + title, '']
            lines += ['- ' + item for item in entry[key]] if entry[key] else ['待记录。' if key == 'validation' else '无。']
            lines += ['']
        lines += ['### 部署状态', '', entry['deployment'], '']
    return '\n'.join(lines)


def public_version(base=BASE):
    product, _ = read_manifest(base)
    info = json.loads((base / 'build-info.json').read_text()) if (base / 'build-info.json').exists() else {}
    return {**product, 'build_hash': info.get('version'), 'source_revision': info.get('source_revision'),
            'source_dirty': info.get('source_dirty', True), 'built_at': info.get('built_at')}


def install(app):
    from fastapi import HTTPException
    @app.get('/version')
    def version():
        try:
            return public_version()
        except (OSError, ValueError):
            raise HTTPException(503, '版本清单暂不可用') from None
    @app.get('/releases')
    def releases():
        try:
            _, history = read_manifest()
            return history
        except (OSError, ValueError):
            raise HTTPException(503, '版本记录暂不可用') from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['check', 'render'])
    parser.add_argument('--base', type=Path, default=BASE)
    parser.add_argument('--output', type=Path, default=BASE.parents[2] / 'docs/releases/lichtv/CHANGELOG.md')
    args = parser.parse_args()
    product, history = read_manifest(args.base)
    rendered = markdown(history)
    if args.command == 'render':
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered)
    elif not args.output.exists() or args.output.read_text() != rendered:
        raise SystemExit('Release changelog drift: run studio_release.py render')
    print(json.dumps({'product': product['product'], 'version': product['version'], 'status': product['status'],
                      'release_count': len(history['releases'])}))


if __name__ == '__main__':
    main()
