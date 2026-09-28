#!/usr/bin/env python3
"""
Parse curl.txt -> save ALL headers -> test -> extract.

Usage:
  1. Copy as cURL from DevTools, paste into curl.txt
  2. python save_curl.py blades
"""
import re
import sys
import json
import requests
from pathlib import Path


def parse_curl(text):
    """Parse cURL command, extract URL, all headers, and cookie."""
    # Normalize line continuations
    text = text.replace('\\\r\n', ' ').replace('\\\n', ' ')
    text = ' '.join(text.split())

    result = {'headers': {}, 'cookie': None, 'url': None}

    # Extract URL (newer Chrome/Edge emit `curl --url '...'`)
    m = re.search(r"curl\s+(?:--url\s+)?'([^']+)'", text)
    if not m:
        m = re.search(r'curl\s+(?:--url\s+)?"([^"]+)"', text)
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


def sanitize_cookie(cookie):
    """Remove cookie entries with embedded double quotes."""
    parts = []
    for entry in cookie.split(';'):
        entry = entry.strip()
        if entry and '"' not in entry:
            parts.append(entry)
    return '; '.join(parts)


def do_request(url, cookie, headers):
    """Make a GET request using requests library."""
    req_headers = {k: v for k, v in headers.items() if k.lower() != 'cookie'}
    req_headers['cookie'] = cookie
    try:
        resp = requests.get(url, headers=req_headers, timeout=15)
        return resp.text.strip()
    except requests.RequestException as e:
        return f"REQUEST_ERROR: {e}"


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

    # Sanitize cookie (remove entries with embedded quotes)
    cookie = sanitize_cookie(cookie)

    print(f"URL: {url}")
    print(f"Cookie: {len(cookie)} chars")
    print(f"Headers: {len(headers)}")
    for name in headers:
        print(f"  {name}")
    print()

    # Test 1: Full headers, original URL
    print("TEST 1: Full headers, original URL...", end=' ')
    resp1 = do_request(url, cookie, headers)
    is_json1 = False
    try:
        j = json.loads(resp1)
        is_json1 = True
        ok1 = j.get('code') != 'INVALID_REQUEST' and j.get('code') != 'AUTHENTICATION_FAILURE'
    except:
        ok1 = bool(resp1) and 'error' not in resp1[:50].lower() and not resp1.startswith('REQUEST_ERROR')
    print(f"{'PASS' if ok1 else 'FAIL'}: {resp1[:100]}")

    # Test 2: Full headers, product test endpoint (auto-detect product)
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
        test_url = 'https://recruit.zoho.com/recruit/v2/settings/modules'
        product = 'recruit'
    elif url and 'flow.zoho.com' in url:
        test_url = 'https://flow.zoho.com/rest/flow-deluge-functions/'
        product = 'flow'
    else:
        test_url = f'https://{crm_domain}/crm/v6/settings/modules?status=visible'
        product = 'crm'

    print(f"TEST 2: Full headers, {product} test endpoint...", end=' ')
    resp2 = do_request(test_url, cookie, headers)
    try:
        j2 = json.loads(resp2)
        if product == 'books':
            ok2 = j2.get('code') == 0
            count = len(j2.get('workflows', []))
        elif product == 'analytics':
            ok2 = j2.get('status') == 'success'
            count = len(j2.get('data', {}).get('DBLIST', {}).get('values', []))
        elif product == 'flow':
            ok2 = 'user_functions' in j2
            count = len(j2.get('user_functions', []))
        elif product == 'recruit':
            ok2 = 'modules' in j2
            count = len(j2.get('modules', []))
        else:
            ok2 = 'modules' in j2
            count = len(j2.get('modules', []))
        print(f"{'PASS' if ok2 else 'FAIL'}: {resp2[:100]}")
        if ok2:
            label = 'workspaces' if product == 'analytics' else ('modules' if product in ('crm', 'recruit') else 'items')
            print(f"  Got {count} {label}")
    except:
        ok2 = False
        print(f"FAIL: {resp2[:100]}")

    # Test 3: Minimal headers, test endpoint
    if product == 'analytics':
        minimal_keys = ('x-zcsrf-token', 'x-requested-with')
    elif product == 'flow':
        minimal_keys = ('scope', 'x-requested-with')
    elif product == 'recruit':
        minimal_keys = ('x-zcsrf-token', 'x-recruit-org', 'x-requested-with')
    elif product == 'books':
        minimal_keys = ('x-zcsrf-token', 'x-requested-with')
    else:
        minimal_keys = ('x-zcsrf-token', 'x-crm-org', 'x-requested-with')

    minimal_headers = {}
    for name, value in headers.items():
        if name.lower() in minimal_keys:
            minimal_headers[name] = value

    print("TEST 3: Minimal headers, test endpoint...", end=' ')
    resp3 = do_request(test_url, cookie, minimal_headers)
    try:
        j3 = json.loads(resp3)
        if product == 'analytics':
            ok3 = j3.get('status') == 'success'
        elif product == 'flow':
            ok3 = 'user_functions' in j3
        elif product == 'recruit':
            ok3 = 'modules' in j3
        elif product == 'books':
            ok3 = j3.get('code') == 0
        else:
            ok3 = 'modules' in j3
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

        extra_headers = {k: v for k, v in headers.items()
                        if k.lower() not in (*minimal_keys, 'cookie')}

        for name, value in extra_headers.items():
            test_headers = {**minimal_headers, name: value}
            resp_test = do_request(test_url, cookie, test_headers)
            try:
                j = json.loads(resp_test)
                if product == 'recruit':
                    works = 'modules' in j
                elif product == 'books':
                    works = j.get('code') == 0
                else:
                    works = 'modules' in j or 'functions' in j
            except:
                works = False

            print(f"  + {name}: {'PASS' if works else 'fail'}")

            if works:
                print(f"\n  >>> '{name}' is the missing required header!")
                print(f"  >>> Value: {value}")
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
        # Use yaml.dump for credential data, then append rate_limiting block
        # with comments (yaml.dump doesn't support comments)
        import yaml
        yaml_path = d / f'{product}.yaml'
        with open(yaml_path, 'w', encoding='utf-8') as f:
            yaml.dump(cred_data, f, default_flow_style=False, sort_keys=False)
            f.write('\n# Rate limiting configuration\n')
            f.write('# Used by: blueprints, flow, recruit modules/workflows, analytics\n')
            f.write('rate_limiting:\n')
            f.write('  base_delay: 4.0\n')
            f.write('  cooldown:\n')
            f.write('    enabled: true\n')
            f.write('    after_requests: 76\n')
            f.write('    duration: 180\n')
            f.write('\n# Default delays for other extractors (not yet configurable)\n')
            f.write('# cadences: 0.25s\n')
            f.write('# schedules: 0.25s\n')
            f.write('# assignment_rules: 0.25s\n')
            f.write('# workflows: 0.5s\n')
            f.write('# functions: 0.5s\n')
            f.write('# books_workflows: 0.5s\n')
            f.write('# books_functions: 0.5s\n')

        print(f"\nSaved to config/{client}/{product}.yaml")
        print(f"  cookie: {len(cookie)} chars")
        print(f"  csrf_token: {len(csrf)} chars")
        print(f"  org_id: {len(org)} chars")
        print(f"  headers: {len(cred_data['headers'])} headers")
        if static:
            print(f"  static_token: {static}")
        if crm_domain != 'crm.zoho.com':
            print(f"  crm_domain: {crm_domain}")

        meta_first = {'recruit': 'modules', 'flow': 'flows', 'analytics': 'workspaces', 'books': 'workflows'}.get(product, 'modules')
        print(f"\nNow run: python extract.py --client {client} --app {product} --meta {meta_first}")


if __name__ == '__main__':
    main()
