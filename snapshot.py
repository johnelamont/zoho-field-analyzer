"""
Snapshot CLI

Copy the current extraction for a client/app into a versioned snapshot,
which can later be compared against a fresh extraction to produce a diff
report.

Usage:
  python snapshot.py --client <client> --app <app>      # creates next vN
  python snapshot.py --client <client> --app all        # snapshots every app
  python snapshot.py --client <client> --app crm --label pre-cleanup
  python snapshot.py --client <client> --list           # list existing snapshots

Layout:
  data/<client>/raw/<app>/                  -> source
  data/<client>/snapshots/v<N>/<app>/       -> snapshot
  data/<client>/snapshots/manifest.yaml     -> metadata + last-used per app
"""
import argparse
import logging
import shutil
import sys
from datetime import datetime
from pathlib import Path

import yaml

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def _manifest_path(client_dir: Path) -> Path:
    return client_dir / 'snapshots' / 'manifest.yaml'


def _load_manifest(client_dir: Path) -> dict:
    path = _manifest_path(client_dir)
    if not path.exists():
        return {'snapshots': [], 'last_per_app': {}}
    with open(path, encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    data.setdefault('snapshots', [])
    data.setdefault('last_per_app', {})
    return data


def _save_manifest(client_dir: Path, manifest: dict):
    path = _manifest_path(client_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        yaml.dump(manifest, f, default_flow_style=False, sort_keys=False)


def _next_version(manifest: dict, app: str) -> str:
    """Return the next vN for this app (per-app counter)."""
    used = [s['version'] for s in manifest['snapshots']
            if s['app'] == app and s['version'].startswith('v')]
    nums = [int(v[1:]) for v in used if v[1:].isdigit()]
    next_n = (max(nums) + 1) if nums else 1
    return f'v{next_n}'


def _list_apps(raw_dir: Path) -> list:
    """List all app subdirectories present under raw/."""
    if not raw_dir.exists():
        return []
    return sorted(p.name for p in raw_dir.iterdir() if p.is_dir())


def _copy_tree(src: Path, dst: Path) -> int:
    """Copy directory tree, return file count."""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    return sum(1 for _ in dst.rglob('*') if _.is_file())


def take_snapshot(client_dir: Path, app: str, label: str = None) -> dict:
    """Take a snapshot of one app's raw extraction.

    Returns a dict with snapshot metadata.
    """
    raw_dir = client_dir / 'raw' / app
    if not raw_dir.exists():
        raise FileNotFoundError(f"No extraction at {raw_dir}")

    manifest = _load_manifest(client_dir)
    version = _next_version(manifest, app)
    snap_dir = client_dir / 'snapshots' / version / app

    logger.info(f"Snapshotting {app}: {raw_dir} -> {snap_dir}")
    file_count = _copy_tree(raw_dir, snap_dir)
    size_bytes = sum(f.stat().st_size for f in snap_dir.rglob('*') if f.is_file())

    entry = {
        'version': version,
        'app': app,
        'label': label or '',
        'taken_at': datetime.now().isoformat(timespec='seconds'),
        'file_count': file_count,
        'size_bytes': size_bytes,
        'source': str(raw_dir.relative_to(client_dir)),
        'path': str(snap_dir.relative_to(client_dir)),
    }
    manifest['snapshots'].append(entry)
    manifest['last_per_app'][app] = version
    _save_manifest(client_dir, manifest)

    size_mb = size_bytes / (1024 * 1024)
    logger.info(f"  {version} created: {file_count} files, {size_mb:.1f} MB")
    return entry


def list_snapshots(client_dir: Path):
    """Print all snapshots for a client."""
    manifest = _load_manifest(client_dir)
    if not manifest['snapshots']:
        print(f"No snapshots for client at {client_dir}")
        return

    last = manifest.get('last_per_app', {})
    print(f"\nSnapshots for {client_dir.name}:")
    print(f"{'Version':<10} {'App':<12} {'Taken':<22} {'Files':>7} {'Size':>10} {'Label'}")
    print('-' * 80)
    for s in manifest['snapshots']:
        size_mb = s.get('size_bytes', 0) / (1024 * 1024)
        marker = '*' if last.get(s['app']) == s['version'] else ' '
        print(f"{marker}{s['version']:<9} {s['app']:<12} {s['taken_at']:<22} "
              f"{s.get('file_count', 0):>7} {size_mb:>8.1f} MB {s.get('label', '')}")
    print("\n* = most recent snapshot for that app")


def main():
    parser = argparse.ArgumentParser(
        description='Snapshot a client extraction for later diff comparison',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python snapshot.py --client lenaswigs --app crm
  python snapshot.py --client lenaswigs --app all
  python snapshot.py --client lenaswigs --app crm --label pre-cleanup
  python snapshot.py --client lenaswigs --list
        """,
    )
    parser.add_argument('--client', required=True, help='Client name')
    parser.add_argument('--app', help='App to snapshot (or "all")')
    parser.add_argument('--label', default='', help='Optional human-readable label')
    parser.add_argument('--data-dir', type=Path, default=Path('data'),
                        help='Base data directory (default: data/)')
    parser.add_argument('--list', action='store_true',
                        help='List existing snapshots and exit')

    args = parser.parse_args()
    client_dir = args.data_dir / args.client

    if not client_dir.exists():
        logger.error(f"Client directory not found: {client_dir}")
        sys.exit(1)

    if args.list:
        list_snapshots(client_dir)
        return

    if not args.app:
        logger.error("Must specify --app <name> or --app all (or use --list)")
        sys.exit(1)

    raw_root = client_dir / 'raw'
    if not raw_root.exists():
        logger.error(f"No raw extraction directory at {raw_root}")
        sys.exit(1)

    if args.app == 'all':
        apps = _list_apps(raw_root)
        if not apps:
            logger.error(f"No apps found under {raw_root}")
            sys.exit(1)
        logger.info(f"Snapshotting all apps: {', '.join(apps)}")
        for app in apps:
            try:
                take_snapshot(client_dir, app, label=args.label)
            except Exception as e:
                logger.error(f"  Failed to snapshot {app}: {e}")
    else:
        take_snapshot(client_dir, args.app, label=args.label)

    print()
    list_snapshots(client_dir)


if __name__ == '__main__':
    main()
