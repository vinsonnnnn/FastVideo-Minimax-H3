"""Maintain private GPU node configuration; never prints API credentials.

Use the gateway virtualenv on the control server. New nodes are disabled until
an operator enables and probes them. This does not rent or provision GPU hosts.
"""
import argparse
import json
from pathlib import Path
import shutil

from studio_accounts import Accounts, Runtime
from studio_gpu_pool import NodeInput, PoolInput


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--panel-url', default='http://127.0.0.1:16008')
    subs = parser.add_subparsers(dest='command', required=True)
    subs.add_parser('init')
    subs.add_parser('list')
    node = subs.add_parser('add')
    node.add_argument('--id', required=True)
    node.add_argument('--name', required=True)
    node.add_argument('--gpu', default='')
    node.add_argument('--base-url', required=True)
    node.add_argument('--catalog', type=Path)
    node.add_argument('--workflows', nargs='+', required=True)
    node.add_argument('--max-concurrency', type=int, default=1)
    for command in ('enable', 'disable', 'drain', 'resume', 'probe'):
        action = subs.add_parser(command)
        action.add_argument('id')
    args = parser.parse_args()
    accounts = Accounts(args.data_dir)
    runtime = Runtime(accounts, args.panel_url, args.data_dir / 'workflow-catalog.json')
    fleet = runtime.fleet
    nodes = fleet.nodes()
    if args.command == 'init':
        if fleet.configured:
            parser.error('Configuration already exists; use add or the software management API')
        nodes[0]['verify_workflows'] = True
        fleet.save(PoolInput(nodes=[NodeInput(**n) for n in nodes]))
    elif args.command == 'add':
        if any(n['id'] == args.id for n in nodes):
            parser.error('Node ID already exists; do not reuse an instance identity')
        item = NodeInput(id=args.id, name=args.name, gpu=args.gpu, base_url=args.base_url,
                         max_concurrency=args.max_concurrency, workflows=args.workflows)
        if args.catalog:
            destination = args.data_dir / 'node-catalogs' / (args.id + '.json')
            if destination.exists():
                parser.error('Private node catalog already exists')
            destination.parent.mkdir(mode=0o700, exist_ok=True)
            shutil.copy2(args.catalog, destination)
            destination.chmod(0o600)
            item.catalog = destination.name
        fleet.save(PoolInput(nodes=[NodeInput(**n) for n in nodes] + [item]))
    elif args.command not in ('list', 'probe'):
        item = next((n for n in nodes if n['id'] == args.id), None)
        if item is None:
            parser.error('Unknown node')
        if args.command in ('enable', 'disable'):
            item['enabled'] = args.command == 'enable'
        else:
            item['draining'] = args.command == 'drain'
        fleet.save(PoolInput(nodes=[NodeInput(**n) for n in nodes]))
    if args.command == 'probe':
        fleet.health(fleet.node(args.id), force=True)
    print(json.dumps(fleet.snapshot(), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
