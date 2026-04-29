#!/usr/bin/env python3
"""
Build script for Zoho Field Analyzer distribution package.

Reads version from VERSION file, copies required files into /dist,
generates setup scripts, and creates a distributable zip.

Usage:
    python build.py
"""
import shutil
import zipfile
import os
from pathlib import Path


def main():
    root = Path(__file__).parent
    version_file = root / 'VERSION'

    if not version_file.exists():
        print("ERROR: VERSION file not found in repo root")
        return

    version = version_file.read_text(encoding='utf-8').strip()
    print(f"Building version {version}...")
    print()

    # Clean and recreate /dist
    dist = root / 'dist'
    if dist.exists():
        shutil.rmtree(dist)
    dist.mkdir()

    # Files to copy from repo root
    root_files = [
        'analyze.py',
        'analyze_creator.py',
        'connection_audit.py',
        'diff.py',                   # NOTE: Diff/snapshot is a work in progress
        'extract.py',
        'help.py',
        'save_curl.py',
        'snapshot.py',               # NOTE: Diff/snapshot is a work in progress
        'webhook_xref.py',
        'requirements.txt',
        'README.md',
        'VERSION',
        'docs/techledger-howto-outline.md',
    ]

    copied_files = []

    for name in root_files:
        src = root / name
        if src.exists():
            dest = dist / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            copied_files.append(name)
        else:
            print(f"  WARNING: {name} not found, skipping")

    # Copy /src directory (exclude __pycache__)
    src_dir = root / 'src'
    if src_dir.exists():
        shutil.copytree(src_dir, dist / 'src',
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        src_count = sum(1 for _ in (dist / 'src').rglob('*') if _.is_file())
        copied_files.append(f'src/ ({src_count} files)')
    else:
        print("  WARNING: src/ directory not found")

    # Copy /config directory (only client_template.yaml)
    config_src = root / 'config'
    config_dist = dist / 'config'
    config_dist.mkdir()
    template = config_src / 'client_template.yaml'
    if template.exists():
        shutil.copy2(template, config_dist / 'client_template.yaml')
        copied_files.append('config/client_template.yaml')
    else:
        print("  WARNING: config/client_template.yaml not found")

    # Create setup.bat
    setup_bat = dist / 'setup.bat'
    setup_bat.write_text(
        '@echo off\r\n'
        'echo Zoho Field Analyzer - Setup\r\n'
        'echo.\r\n'
        '\r\n'
        'python --version >nul 2>&1\r\n'
        'if errorlevel 1 (\r\n'
        '    echo ERROR: Python is not installed or not in PATH.\r\n'
        '    echo Please install Python 3.8 or higher from https://python.org\r\n'
        '    pause\r\n'
        '    exit /b 1\r\n'
        ')\r\n'
        '\r\n'
        'for /f "tokens=2 delims= " %%v in (\'python --version\') do set PYVER=%%v\r\n'
        'for /f "tokens=1,2 delims=." %%a in ("%PYVER%") do (\r\n'
        '    if %%a LSS 3 (\r\n'
        '        echo ERROR: Python 3.8 or higher is required. Found Python %PYVER%\r\n'
        '        pause\r\n'
        '        exit /b 1\r\n'
        '    )\r\n'
        '    if %%a EQU 3 if %%b LSS 8 (\r\n'
        '        echo ERROR: Python 3.8 or higher is required. Found Python %PYVER%\r\n'
        '        pause\r\n'
        '        exit /b 1\r\n'
        '    )\r\n'
        ')\r\n'
        '\r\n'
        'echo Creating virtual environment...\r\n'
        'if exist venv (\r\n'
        '    echo Virtual environment already exists, skipping creation.\r\n'
        ') else (\r\n'
        '    python -m venv venv\r\n'
        '    if errorlevel 1 (\r\n'
        '        echo ERROR: Failed to create virtual environment.\r\n'
        '        pause\r\n'
        '        exit /b 1\r\n'
        '    )\r\n'
        ')\r\n'
        '\r\n'
        'echo Activating virtual environment...\r\n'
        'call venv\\Scripts\\activate.bat\r\n'
        '\r\n'
        'echo Installing dependencies...\r\n'
        'pip install -r requirements.txt\r\n'
        'if errorlevel 1 (\r\n'
        '    echo ERROR: Failed to install dependencies.\r\n'
        '    pause\r\n'
        '    exit /b 1\r\n'
        ')\r\n'
        '\r\n'
        'echo.\r\n'
        'echo Setup complete!\r\n'
        'echo.\r\n'
        'echo To activate the virtual environment in future sessions:\r\n'
        'echo   venv\\Scripts\\activate\r\n'
        'echo.\r\n'
        'echo Then run "python help.py" to get started.\r\n'
        'pause\r\n',
        encoding='utf-8'
    )
    copied_files.append('setup.bat')

    # Create setup.sh
    setup_sh = dist / 'setup.sh'
    setup_sh.write_text(
        '#!/bin/bash\n'
        'echo "Zoho Field Analyzer - Setup"\n'
        'echo\n'
        '\n'
        'if ! command -v python3 &> /dev/null; then\n'
        '    echo "ERROR: Python 3 is not installed or not in PATH."\n'
        '    echo "Please install Python 3.8 or higher."\n'
        '    exit 1\n'
        'fi\n'
        '\n'
        'PYVER=$(python3 -c "import sys; print(f\'{sys.version_info.major}.{sys.version_info.minor}\')")\n'
        'PYMAJOR=$(echo $PYVER | cut -d. -f1)\n'
        'PYMINOR=$(echo $PYVER | cut -d. -f2)\n'
        '\n'
        'if [ "$PYMAJOR" -lt 3 ] || ([ "$PYMAJOR" -eq 3 ] && [ "$PYMINOR" -lt 8 ]); then\n'
        '    echo "ERROR: Python 3.8 or higher is required. Found Python $PYVER"\n'
        '    exit 1\n'
        'fi\n'
        '\n'
        'echo "Creating virtual environment..."\n'
        'if [ -d "venv" ]; then\n'
        '    echo "Virtual environment already exists, skipping creation."\n'
        'else\n'
        '    python3 -m venv venv\n'
        '    if [ $? -ne 0 ]; then\n'
        '        echo "ERROR: Failed to create virtual environment."\n'
        '        exit 1\n'
        '    fi\n'
        'fi\n'
        '\n'
        'echo "Activating virtual environment..."\n'
        'source venv/bin/activate\n'
        '\n'
        'echo "Installing dependencies..."\n'
        'pip install -r requirements.txt\n'
        'if [ $? -ne 0 ]; then\n'
        '    echo "ERROR: Failed to install dependencies."\n'
        '    exit 1\n'
        'fi\n'
        '\n'
        'echo\n'
        'echo "Setup complete!"\n'
        'echo\n'
        'echo "To activate the virtual environment in future sessions:"\n'
        'echo "  source venv/bin/activate"\n'
        'echo\n'
        'echo "Then run \'python3 help.py\' to get started."\n',
        encoding='utf-8'
    )
    copied_files.append('setup.sh')

    # Create zip
    zip_name = f'techledger-{version}.zip'
    zip_path = dist / zip_name

    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for item in dist.rglob('*'):
            if item == zip_path:
                continue
            if item.is_file():
                arcname = item.relative_to(dist)
                zf.write(item, arcname)

    zip_size = zip_path.stat().st_size
    if zip_size > 1024 * 1024:
        size_str = f'{zip_size / (1024 * 1024):.1f} MB'
    else:
        size_str = f'{zip_size / 1024:.1f} KB'

    # Summary
    print("=" * 50)
    print(f"BUILD COMPLETE")
    print("=" * 50)
    print(f"  Version:  {version}")
    print(f"  Files:    {len(copied_files)} items")
    for f in copied_files:
        print(f"            - {f}")
    print(f"  Zip:      {zip_name} ({size_str})")
    print(f"  Output:   {dist.resolve()}")
    print()


if __name__ == '__main__':
    main()
