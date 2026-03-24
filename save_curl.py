#!/usr/bin/env python3
"""
Parse curl.txt -> save ALL headers -> test -> extract.

The problem: Zoho requires more headers than just cookie/csrf/org.
Solution: Save every header from the working cURL and replay them all.

Usage:
  1. Copy as cURL from DevTools, paste into curl.txt
  2. python save_curl.py blades
"""
import re
import sys
import subprocess
import json
from pathlib import Path


def parse_curl(text):
    """Parse cURL command, extract URL, all headers, and cookie."""
    # Normalize line continuations
    text = text.replace('\\\r\n', ' ').replace('\\\n', ' ')
    text = ' '.join(text.split())
    
    result = {'headers': {}, 'cookie': None, 'url': None}
    
    # Extract URL
    m = re.search(r"curl\s+'([^']+)'", text)
    if not m:
        m = re.search(r'curl\s+"([^"]+)"', text)
    if m:
        result['url'] = m.group(1)
    
    # Extract -b cookie
    m = re.search(r"-b\s+'([^']+)'", text)
    if not m:
        m = re.search(r'-b\s+"([^"]+)"', text)
    if m:
        result['cookie'] = m.group(1)
    
    # Extract all -H headers
    for m in re.finditer(r"-H\s+'([^']+)'", text):
        hdr = m.group(1)
        if ':' in hdr:
            name, value = hdr.split(':', 1)
            result['headers'][name.strip()] = value.strip()
    
    # Also check for Cookie in -H headers
    if not result['cookie']:
        for name, value in result['headers'].items():
            if name.lower() == 'cookie':
                result['cookie'] = value
                break
    
    return result


def build_ps1_cmd(url, cookie, headers):
    """Build a PowerShell curl.exe command string."""
    parts = ['curl.exe -s']
    
    # URL
    safe_url = url.replace('`', '``')
    parts.append(f'"{safe_url}"')
    
    # Cookie via -b
    safe_cookie = cookie.replace('`', '``').replace('"', '`"')
    parts.append(f'-b "{safe_cookie}"')
    
    # All headers
    for name, value in headers.items():
        # Skip cookie header if we're using -b
        if name.lower() == 'cookie':
            continue
        safe_val = value.replace('`', '``').replace('"', '`"')
        parts.append(f'-H "{name}: {safe_val}"')
    
    return ' '.join(parts)


def run_ps1(cmd):
    """Write PS1 and execute it."""
    ps1_path = Path('_tmp_test.ps1')
    ps1_path.write_text(cmd, encoding='utf-8')
    
    try:
        result = subprocess.run(
            ['powershell', '-ExecutionPolicy', 'Bypass', '-File', str(ps1_path)],
            capture_output=True, text=True, timeout=15
        )
        return result.stdout.strip()
    finally:
        ps1_path.unlink(missing_ok=True)


def main():
    client = sys.argv[1] if len(sys.argv) > 1 else 'blades'
    curl_file = sys.argv[2] if len(sys.argv) > 2 else 'curl.txt'
    
    if not Path(curl_file).exists():
        print(f"Missing: {curl_file}")
        sys.exit(1)
    
    text = Path(curl_file).read_text(encoding='utf-8')
    parsed = parse_curl(text)
    
    cookie = parsed['cookie']
    headers = parsed['headers']
    url = parsed['url']
    
    if not cookie:
        print("No cookie found in cURL")
        sys.exit(1)
    
    print(f"URL: {url}")
    print(f"Cookie: {len(cookie)} chars")
    print(f"Headers: {len(headers)}")
    for name in headers:
        print(f"  {name}")
    print()
    
    # Test 1: Full headers, original URL
    print("TEST 1: Full headers, original URL...", end=' ')
    cmd1 = build_ps1_cmd(url, cookie, headers)
    resp1 = run_ps1(cmd1)
    ok1 = resp1 and ('error' not in resp1.lower() or 'functions' in resp1.lower())
    # Better check: not an error response
    is_json1 = False
    try:
        j = json.loads(resp1)
        is_json1 = True
        ok1 = j.get('code') != 'INVALID_REQUEST' and j.get('code') != 'AUTHENTICATION_FAILURE'
    except:
        ok1 = bool(resp1) and 'error' not in resp1[:50].lower()
    print(f"{'PASS' if ok1 else 'FAIL'}: {resp1[:100]}")
    
    # Test 2: Full headers, functions endpoint (auto-detect product)
    # Detect CRM domain variant (crm.zoho.com vs crmplus.zoho.com)
    crm_domain = 'crm.zoho.com'
    if url and 'crmplus.zoho.com' in url:
        crm_domain = 'crmplus.zoho.com'

    if url and 'books.zoho.com' in url:
        # Extract org_id from URL for Books
        books_org_match = re.search(r'organization_id=(\d+)', url)
        books_org_id = books_org_match.group(1) if books_org_match else ''
        test_url = f'https://books.zoho.com/api/v3/settings/workflows?page=1&per_page=1&filter_by=Entity.All%2CStatus.All&organization_id={books_org_id}'
        product = 'books'
    elif url and 'analytics.zoho.com' in url:
        test_url = 'https://analytics.zoho.com/reportsapi/HOMEPAGEINFO'
        product = 'analytics'
    elif url and 'recruit.zoho.com' in url:
        test_url = 'https://recruit.zoho.com/recruit/v2/settings/functions?type=org&start=1&limit=2'
        product = 'recruit'
    elif url and 'flow.zoho.com' in url:
        test_url = 'https://flow.zoho.com/rest/flow-deluge-functions/'
        product = 'flow'
    else:
        test_url = f'https://{crm_domain}/crm/v2/settings/functions?type=org&start=1&limit=2'
        product = 'crm'
    print(f"TEST 2: Full headers, {product} functions endpoint...", end=' ')
    cmd2 = build_ps1_cmd(test_url, cookie, headers)
    resp2 = run_ps1(cmd2)
    try:
        j2 = json.loads(resp2)
        # Each product has a different success indicator
        if product == 'books':
            ok2 = j2.get('code') == 0
            count = len(j2.get('workflows', []))
        elif product == 'analytics':
            ok2 = j2.get('status') == 'success'
            count = len(j2.get('data', {}).get('DBLIST', {}).get('values', []))
        elif product == 'flow':
            ok2 = 'user_functions' in j2
            count = len(j2.get('user_functions', []))
        else:
            ok2 = 'functions' in j2
            count = len(j2.get('functions', []))
        print(f"{'PASS' if ok2 else 'FAIL'}: {resp2[:100]}")
        if ok2:
            label = 'workspaces' if product == 'analytics' else 'functions'
            print(f"  Got {count} {label}")
    except:
        ok2 = False
        print(f"FAIL: {resp2[:100]}")
    
    # Test 3: Minimal headers (just auth), functions endpoint
    minimal_headers = {}
    if product == 'books':
        # Books uses its own CSRF token format and source header
        minimal_keys = ('x-zcsrf-token', 'x-zb-source', 'x-requested-with')
    elif product == 'analytics':
        # Analytics may only need cookies; try minimal auth headers
        minimal_keys = ('x-zcsrf-token', 'x-requested-with')
    elif product == 'flow':
        # Flow uses scope header instead of x-crm-org/x-zcsrf-token
        minimal_keys = ('scope', 'x-requested-with')
    elif product == 'recruit':
        # Recruit uses x-recruit-org instead of x-crm-org
        minimal_keys = ('x-zcsrf-token', 'x-recruit-org', 'x-requested-with')
    else:
        minimal_keys = ('x-zcsrf-token', 'x-crm-org', 'x-requested-with')
    for name, value in headers.items():
        if name.lower() in minimal_keys:
            minimal_headers[name] = value
    
    print("TEST 3: Minimal headers, functions endpoint...", end=' ')
    cmd3 = build_ps1_cmd(test_url, cookie, minimal_headers)
    resp3 = run_ps1(cmd3)
    try:
        j3 = json.loads(resp3)
        if product == 'books':
            ok3 = j3.get('code') == 0
        elif product == 'analytics':
            ok3 = j3.get('status') == 'success'
        elif product == 'flow':
            ok3 = 'user_functions' in j3
        else:
            ok3 = 'functions' in j3
        print(f"{'PASS' if ok3 else 'FAIL'}: {resp3[:100]}")
    except:
        ok3 = False
        print(f"FAIL: {resp3[:100]}")
    
    print()
    
    if not ok1 and not ok2:
        print("FAIL: All tests failed. Credentials expired. Try again faster.")
        sys.exit(1)
    
    # Find which headers matter
    if ok2 and not ok3:
        print("Full headers work, minimal don't. Finding required headers...")
        print()
        
        # Try adding headers one at a time to minimal
        extra_headers = {k: v for k, v in headers.items()
                        if k.lower() not in ('x-zcsrf-token', 'x-crm-org', 'x-recruit-org', 'x-requested-with', 'cookie')}
        
        for name, value in extra_headers.items():
            test_headers = {**minimal_headers, name: value}
            cmd_test = build_ps1_cmd(test_url, cookie, test_headers)
            resp_test = run_ps1(cmd_test)
            try:
                j = json.loads(resp_test)
                works = 'functions' in j
            except:
                works = False
            
            print(f"  + {name}: {'PASS' if works else 'fail'}")
            
            if works:
                print(f"\n  >>> '{name}' is the missing required header!")
                print(f"  >>> Value: {value}")
                # Save this header to config
                break
    
    # Save credentials
    if ok1 or ok2:
        d = Path('config') / client
        d.mkdir(parents=True, exist_ok=True)

        # Build credential values
        csrf = headers.get('x-zcsrf-token', '')

        # Get org_id from headers (try both CRM and Recruit header names)
        org = headers.get('x-crm-org', '') or headers.get('x-recruit-org', '')

        # If no org in headers, try to extract from URL
        if not org and url:
            org_match = re.search(r'/org(\d+)/', url)
            if org_match:
                org = org_match.group(1)

        # Books: org_id from organization_id URL param or referer path
        if not org and url:
            org_match = re.search(r'organization_id=(\d+)', url)
            if org_match:
                org = org_match.group(1)
        if not org and url:
            referer = headers.get('referer', '')
            org_match = re.search(r'/app/(\d+)', referer)
            if org_match:
                org = org_match.group(1)

        static = headers.get('x-static-version', '')

        # Build per-app YAML credential data
        cred_data = {
            'cookie': cookie,
            'csrf_token': csrf,
            'org_id': org,
            'headers': {k: v for k, v in headers.items() if k.lower() != 'cookie'},
        }
        if static:
            cred_data['static_token'] = static
        if crm_domain != 'crm.zoho.com':
            cred_data['crm_domain'] = crm_domain

        # Write per-app YAML: config/<client>/<app>.yaml
        import yaml
        yaml_path = d / f'{product}.yaml'
        with open(yaml_path, 'w', encoding='utf-8') as f:
            yaml.dump(cred_data, f, default_flow_style=False, sort_keys=False)

        print(f"\nSaved to config/{client}/{product}.yaml")
        print(f"  cookie: {len(cookie)} chars")
        print(f"  csrf_token: {len(csrf)} chars")
        print(f"  org_id: {len(org)} chars")
        print(f"  headers: {len(cred_data['headers'])} headers")
        if static:
            print(f"  static_token: {static}")
        if crm_domain != 'crm.zoho.com':
            print(f"  crm_domain: {crm_domain}")

        meta_first = {'recruit': 'functions', 'flow': 'flows', 'analytics': 'workspaces', 'books': 'workflows'}.get(product, 'modules')
        print(f"\nNow run: python extract.py --client {client} --app {product} --meta {meta_first}")


if __name__ == '__main__':
    main()
