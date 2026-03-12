"""
Data Migration Script — Legacy to New Layout

Restructures existing data directories to the new consolidated layout:

  config/blades/cookie.txt          -> config/blades/crm.yaml
  config/blades-recruit/cookie.txt  -> config/blades/recruit.yaml
  config/blades-flow/cookie.txt     -> config/blades/flow.yaml

  data/blades/raw/modules/          -> data/blades/raw/crm/modules/
  data/blades-recruit/raw/recruit_modules/ -> data/blades/raw/recruit/modules/
  data/blades-flow/raw/flow_functions/     -> data/blades/raw/flow/functions/

  output/blades/                    -> data/blades/output/
  output/blades-recruit/            -> data/blades/output/recruit/

Interactive: shows plan, confirms before moving. Does not delete old dirs.

Usage:
  python migrate_data.py                    # dry-run (shows plan)
  python migrate_data.py --execute          # actually move files
  python migrate_data.py --client blades    # migrate specific client only
"""
import argparse
import shutil
import sys
from pathlib import Path

# Map of legacy subdir prefixes to (app, clean_name)
SUBDIR_RENAMES = {
    'recruit_modules': ('recruit', 'modules'),
    'recruit_blueprints': ('recruit', 'blueprints'),
    'recruit_workflows': ('recruit', 'workflows'),
    'recruit_functions': ('recruit', 'functions'),
    'flow_functions': ('flow', 'functions'),
    'flow_flows': ('flow', 'flows'),
    'analytics_workspaces': ('analytics', 'workspaces'),
}

# App detection from client suffix
SUFFIX_TO_APP = {
    'recruit': 'recruit',
    'flow': 'flow',
    'analytics': 'analytics',
}


def get_base_client(dirname):
    """Extract base client name: 'blades-recruit' -> ('blades', 'recruit')"""
    for suffix, app in SUFFIX_TO_APP.items():
        if dirname.endswith(f"-{suffix}"):
            return dirname[:-(len(suffix) + 1)], app
    return dirname, 'crm'


def discover_migrations(root: Path, client_filter: str = None):
    """Discover all needed migrations. Returns list of (src, dst, description) tuples."""
    migrations = []
    data_dir = root / 'data'
    config_dir = root / 'config'
    output_dir = root / 'output'

    seen_clients = set()

    # --- Config migrations ---
    if config_dir.is_dir():
        for item in sorted(config_dir.iterdir()):
            if item.is_dir():
                base, app = get_base_client(item.name)
                if client_filter and base != client_filter:
                    continue

                # Legacy: config/<client>-<app>/cookie.txt -> config/<client>/<app>.yaml
                # (can't auto-convert text creds to YAML, just note it)
                cookie = item / 'cookie.txt'
                if cookie.exists() and app != 'crm':
                    dst = config_dir / base / f'{app}.yaml'
                    if not dst.exists():
                        migrations.append((
                            cookie,
                            dst,
                            f"config: {item.name}/cookie.txt -> {base}/{app}.yaml [MANUAL - re-run save_curl.py]"
                        ))

    # --- Data migrations ---
    if data_dir.is_dir():
        for d in sorted(data_dir.iterdir()):
            if not d.is_dir():
                continue

            base, app = get_base_client(d.name)
            if client_filter and base != client_filter:
                continue
            seen_clients.add(base)

            raw = d / 'raw'
            if not raw.is_dir():
                continue

            for subdir in sorted(raw.iterdir()):
                if not subdir.is_dir():
                    continue

                subdir_name = subdir.name

                if subdir_name in SUBDIR_RENAMES:
                    # Prefixed subdir -> clean name under correct app dir
                    target_app, clean_name = SUBDIR_RENAMES[subdir_name]
                    dst = data_dir / base / 'raw' / target_app / clean_name
                    if not dst.exists():
                        migrations.append((
                            subdir,
                            dst,
                            f"data: {d.name}/raw/{subdir_name}/ -> {base}/raw/{target_app}/{clean_name}/"
                        ))
                elif subdir_name in ('crm', 'recruit', 'flow', 'analytics'):
                    continue  # Already new layout app dir
                elif app == 'crm':
                    # CRM subdirs (modules, blueprints, etc.) move under crm/
                    dst = data_dir / base / 'raw' / 'crm' / subdir_name
                    if not dst.exists():
                        migrations.append((
                            subdir,
                            dst,
                            f"data: {d.name}/raw/{subdir_name}/ -> {base}/raw/crm/{subdir_name}/"
                        ))
                else:
                    # Non-CRM, non-prefixed: move under app dir
                    dst = data_dir / base / 'raw' / app / subdir_name
                    if not dst.exists():
                        migrations.append((
                            subdir,
                            dst,
                            f"data: {d.name}/raw/{subdir_name}/ -> {base}/raw/{app}/{subdir_name}/"
                        ))

    # --- Output migrations ---
    if output_dir.is_dir():
        for d in sorted(output_dir.iterdir()):
            if not d.is_dir():
                continue

            base, app = get_base_client(d.name)
            if client_filter and base != client_filter:
                continue

            if app == 'crm':
                dst = data_dir / base / 'output'
            else:
                dst = data_dir / base / 'output' / app

            if not dst.exists() or not list(dst.glob('*_field_analysis.html')):
                migrations.append((
                    d,
                    dst,
                    f"output: output/{d.name}/ -> data/{base}/output/{app + '/' if app != 'crm' else ''}"
                ))

    return migrations


def main():
    parser = argparse.ArgumentParser(
        description='Migrate legacy data layout to new consolidated structure'
    )
    parser.add_argument('--execute', action='store_true',
                        help='Actually perform the migration (default is dry-run)')
    parser.add_argument('--client', help='Migrate specific client only')
    args = parser.parse_args()

    root = Path('.')
    if not (root / 'data').is_dir() and not (root / 'config').is_dir():
        print("Error: Run from project root (where data/ and config/ are)")
        sys.exit(1)

    migrations = discover_migrations(root, client_filter=args.client)

    if not migrations:
        print("Nothing to migrate! Your data is already in the new layout.")
        print("  (or no legacy data was found)")
        return

    print(f"\nFound {len(migrations)} migration(s):\n")
    for src, dst, desc in migrations:
        print(f"  {desc}")

    manual = [m for m in migrations if 'MANUAL' in m[2]]
    auto = [m for m in migrations if 'MANUAL' not in m[2]]

    if manual:
        print(f"\n  NOTE: {len(manual)} migration(s) require manual action (re-run save_curl.py)")

    if not args.execute:
        print(f"\nDry run — no files moved.")
        print(f"Run with --execute to perform the migration.")
        return

    # Execute
    print(f"\nExecuting {len(auto)} auto-migration(s)...")
    success = 0
    failed = 0

    for src, dst, desc in auto:
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst) if src.is_dir() else shutil.copy2(src, dst)
            print(f"  OK: {desc}")
            success += 1
        except Exception as e:
            print(f"  FAIL: {desc}")
            print(f"        {e}")
            failed += 1

    print(f"\nDone: {success} succeeded, {failed} failed")
    if success > 0:
        print("\nOriginal directories were NOT deleted.")
        print("Verify the migration, then remove old dirs manually if desired.")


if __name__ == '__main__':
    main()
