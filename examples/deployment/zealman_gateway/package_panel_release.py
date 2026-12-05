"""Package matching, committed LichTV frontend/API builds for deployment."""
import argparse
import json
from pathlib import Path
import subprocess
import tarfile

from studio_release import read_manifest


BASE = Path(__file__).resolve().parent
API_FILES = (
    'studio_api.py', 'studio_ratios.py', 'studio_text_queue.py', 'studio_accounts.py', 'studio_wallet.py', 'studio_canvas.py', 'studio_story.py',
    'studio_director.py', 'studio_operations.py', 'studio_runs.py', 'studio_gpu_pool.py',
    'manage_gpu_nodes.py', 'studio_payments.py', 'configure_account_gateway.py',
    'studio_partner_video.py', 'studio_partner_config.py', 'studio_partner_store.py', 'studio_partner_runner.py', 'manage_partner_video.py', 'partner-video.example.json', 'lichtv-partner-api.conf',
    'studio_library.py', 'studio_asset_pipeline.py', 'studio_node_canvas.py', 'studio_image_jobs.py', 'studio_release.py', 'product-version.json', 'release-notes.json',
    'lab-cases.json', 'story_skills',
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--ip', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    product, _ = read_manifest()
    manifests = [json.loads((folder / 'release.json').read_text()) for folder in (args.root, args.ip)]
    identity = [(m['product_version'], m['version'], m['source_revision']) for m in manifests]
    repo = BASE.parents[2]
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True).strip()
    dirty = subprocess.check_output([
        'git', 'status', '--porcelain', '--', 'examples/deployment/zealman_gateway', 'docs/releases/lichtv'
    ], cwd=repo, text=True)
    if dirty or product['status'] != 'released' or len(set(identity)) != 1:
        raise SystemExit('Commit and finalize matching release builds before packaging')
    if any(m.get('source_dirty', True) or m.get('release_status') != 'released' or
           m['source_revision'] != revision or m['product_version'] != product['version'] for m in manifests):
        raise SystemExit('Builds do not match the current committed release')
    args.output.mkdir(parents=True, exist_ok=True)
    targets = [args.output / ('lichtv-members-' + kind + '.tgz') for kind in ('root', 'ip', 'api')]
    if any(path.exists() for path in targets):
        raise SystemExit('Choose an empty output directory; release bundles are immutable')
    for folder, target in zip((args.root, args.ip), targets):
        with tarfile.open(target, 'w:gz') as archive:
            for path in sorted(folder.iterdir()):
                archive.add(path, arcname=path.name)
    with tarfile.open(targets[2], 'w:gz') as archive:
        for name in API_FILES:
            archive.add(BASE / name, arcname=name)
        archive.add(args.root / 'release.json', arcname='build-info.json')
    print(json.dumps({key: value for key, value in manifests[0].items() if key != 'assets'}))


if __name__ == '__main__':
    main()
