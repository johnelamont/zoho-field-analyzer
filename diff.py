"""
Extraction Diff CLI

Compare two snapshots of a client's extraction (or a snapshot vs current)
and produce HTML / Markdown / CSV reports.

Usage:
  python diff.py --client lenaswigs --app crm
      # current vs latest snapshot for that app

  python diff.py --client lenaswigs --app crm --from v1
      # current vs v1

  python diff.py --client lenaswigs --app crm --from v1 --to v2
      # v1 vs v2 (both snapshots)

  python diff.py --client lenaswigs --app all
      # diff every app present, comparing current vs latest snapshot

Output: data/<client>/diffs/<app>_<from>-vs-<to>_<timestamp>/
        ├── diff.html
        ├── diff.md
        └── diff.csv
"""
import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

import yaml

from src.diff.engine import compute_diff
from src.diff.reports import write_html, write_markdown, write_audit_csv

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def _load_manifest(client_dir: Path) -> dict:
    p = client_dir / 'snapshots' / 'manifest.yaml'
    if not p.exists():
        return {'snapshots': [], 'last_per_app': {}}
    with open(p, encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    data.setdefault('snapshots', [])
    data.setdefault('last_per_app', {})
    return data


def _resolve_snapshot(client_dir: Path, app: str, version: str) -> Path:
    """Resolve a snapshot version to its directory path."""
    snap = client_dir / 'snapshots' / version / app
    if not snap.exists():
        raise FileNotFoundError(f"Snapshot not found: {snap}")
    return snap


def _resolve_side(client_dir: Path, app: str, label: str) -> tuple:
    """Resolve a side label (current, vN, latest) to (root_path, display_label)."""
    if label in ('current', 'now'):
        return client_dir / 'raw' / app, 'current'
    if label in ('latest', 'last'):
        manifest = _load_manifest(client_dir)
        last = manifest.get('last_per_app', {}).get(app)
        if not last:
            raise ValueError(f"No snapshots exist for {app}")
        return _resolve_snapshot(client_dir, app, last), last
    return _resolve_snapshot(client_dir, app, label), label


def _list_apps_with_snapshots(client_dir: Path) -> list:
    manifest = _load_manifest(client_dir)
    return sorted(manifest.get('last_per_app', {}).keys())


def diff_one_app(client_dir: Path, client: str, app: str,
                 from_label: str, to_label: str) -> Path:
    """Run the diff for one app and write all three reports.

    Returns the output directory path.
    """
    from_root, from_resolved = _resolve_side(client_dir, app, from_label)
    to_root, to_resolved = _resolve_side(client_dir, app, to_label)

    if not from_root.exists():
        raise FileNotFoundError(f"From side does not exist: {from_root}")
    if not to_root.exists():
        raise FileNotFoundError(f"To side does not exist: {to_root}")

    logger.info(f"")
    logger.info(f"=== Diffing {app} ===")
    logger.info(f"  from: {from_resolved} ({from_root})")
    logger.info(f"  to:   {to_resolved} ({to_root})")

    summary = compute_diff(
        from_root=from_root,
        to_root=to_root,
        client=client,
        app=app,
        from_label=from_resolved,
        to_label=to_resolved,
    )

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    safe_from = from_resolved.replace('/', '-')
    safe_to = to_resolved.replace('/', '-')
    out_dir = client_dir / 'diffs' / f"{app}_{safe_from}-vs-{safe_to}_{timestamp}"

    write_html(summary, out_dir / 'diff.html', from_root=from_root, to_root=to_root)
    write_markdown(summary, out_dir / 'diff.md')
    write_audit_csv(summary, out_dir / 'audit.csv')

    logger.info(f"  Output: {out_dir}")
    return out_dir


def main():
    parser = argparse.ArgumentParser(
        description='Compare extraction snapshots and generate diff reports',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument('--client', required=True, help='Client name')
    parser.add_argument('--app', required=True,
                        help='App to diff, or "all" for every app with snapshots')
    parser.add_argument('--from', dest='from_label', default='latest',
                        help='From side: vN | latest | current (default: latest snapshot)')
    parser.add_argument('--to', dest='to_label', default='current',
                        help='To side:   vN | latest | current (default: current)')
    parser.add_argument('--data-dir', type=Path, default=Path('data'),
                        help='Base data directory (default: data/)')

    args = parser.parse_args()
    client_dir = args.data_dir / args.client

    if not client_dir.exists():
        logger.error(f"Client directory not found: {client_dir}")
        sys.exit(1)

    if args.app == 'all':
        apps = _list_apps_with_snapshots(client_dir)
        if not apps:
            logger.error(f"No snapshots found for any app in {client_dir}")
            sys.exit(1)
        logger.info(f"Diffing all apps with snapshots: {', '.join(apps)}")
        for app in apps:
            try:
                diff_one_app(client_dir, args.client, app,
                             args.from_label, args.to_label)
            except Exception as e:
                logger.error(f"  Failed to diff {app}: {e}")
    else:
        diff_one_app(client_dir, args.client, args.app,
                     args.from_label, args.to_label)


if __name__ == '__main__':
    main()
