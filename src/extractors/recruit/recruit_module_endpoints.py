"""
Zoho Recruit Module Field Endpoint Generator

Given the module list endpoint, this script:
1. Fetches the module list HTML
2. Extracts modules that have data-params with a "module" key (layout-enabled modules)
3. Hits PageLayout.do for each module to get layout IDs
4. Generates CustomModule.do endpoints for full field/section details

Usage:
    python recruit_module_endpoints.py --cookie "ZSESSIONID=abc123; ..."

The cookie must be a valid authenticated Zoho Recruit session cookie.
"""

import argparse
import json
import re
import sys
from html import unescape
from urllib.parse import quote_plus

import requests


BASE_URL = "https://recruit.zoho.com/recruit/org645207109"
MODULE_LIST_URL = f"{BASE_URL}/CustomModule.do?action=moduleList"


def fetch_html(url: str, cookie: str) -> str:
    """Fetch HTML content from a Zoho Recruit endpoint."""
    headers = {
        "Cookie": cookie,
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    resp = requests.get(url, headers=headers)
    resp.raise_for_status()
    return resp.text


def parse_module_list(html: str) -> list[dict]:
    """
    Parse the module list HTML and extract modules that have
    data-params containing a "module" key.
    
    Handles multiple formats:
      - HTML-encoded: data-params="{&#34;module&#34;:&#34;Potentials&#34;,...}"
      - Double-quoted JSON: data-params='{"module":"Potentials",...}'
      - Loose spacing: data-params = '{"module" :"Leads" ,...}'
    
    Returns list of dicts with 'module' and 'displayLabel' keys.
    """
    modules = {}

    # Broad capture: both quote styles, allows whitespace around '='
    all_params = re.findall(r'data-params\s*=\s*"([^"]+)"', html)
    all_params += re.findall(r"data-params\s*=\s*'([^']+)'", html)

    for raw in all_params:
        decoded = unescape(raw.strip())
        try:
            params = json.loads(decoded)
            if "module" in params:
                mod = params["module"].strip()
                label = params.get("displayLabel", mod).strip()
                if mod not in modules:
                    modules[mod] = label
        except (json.JSONDecodeError, KeyError, TypeError):
            continue

    return [{"module": mod, "displayLabel": label} for mod, label in modules.items()]


def get_layout_url(module: str, display_label: str) -> str:
    """Build the PageLayout.do URL for a given module."""
    label_encoded = quote_plus(display_label)
    return (
        f"{BASE_URL}/PageLayout.do?"
        f"innerTab=layouts&operation=edit"
        f"&module={module}"
        f"&displayLabel={label_encoded}"
        f"&action=showLayoutList"
    )


def parse_layout_response(html: str) -> list[dict]:
    """
    Parse the PageLayout.do response to extract layout IDs and names.
    
    Looks for:
      - CrmPageLayout.layoutIdNameMap = {"id":"name", ...};
      - layoutTabId hidden input value
    """
    layouts = []

    # Extract tabId
    tab_match = re.search(r"id='layoutTabId'\s*value='(\d+)'", html)
    tab_id = tab_match.group(1) if tab_match else None

    # Extract layoutIdNameMap
    map_match = re.search(r'layoutIdNameMap\s*=\s*(\{[^}]+\})', html)
    if map_match:
        try:
            layout_map = json.loads(map_match.group(1))
            for layout_id, layout_name in layout_map.items():
                layouts.append({
                    "tabId": tab_id,
                    "layoutId": layout_id,
                    "layoutName": layout_name
                })
        except json.JSONDecodeError:
            pass

    return layouts


def get_field_detail_url(tab_id: str, layout_id: str) -> str:
    """Build the CustomModule.do field detail endpoint URL."""
    return (
        f"{BASE_URL}/CustomModule.do?"
        f"action=getExistedSectionAndFieldDetails"
        f"&operation=edit"
        f"&tabId={tab_id}"
        f"&layoutId={layout_id}"
        f"&layoutOperation=edit"
    )


def main():
    parser = argparse.ArgumentParser(
        description="Generate Zoho Recruit field-detail endpoints for all layout-enabled modules."
    )
    parser.add_argument(
        "--cookie",
        required=False,
        help="Authenticated Zoho session cookie string. "
             "If omitted, uses the uploaded HTML file and outputs PageLayout URLs only."
    )
    parser.add_argument(
        "--html-file",
        required=False,
        help="Path to a local HTML file (module list) instead of fetching from Zoho."
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="If cookie is provided, fetch PageLayout.do for each module to resolve layout IDs "
             "and output final CustomModule.do endpoints."
    )
    args = parser.parse_args()

    # Step 1: Get module list HTML
    if args.html_file:
        print(f"[*] Reading module list from: {args.html_file}")
        with open(args.html_file, "r", encoding="utf-8") as f:
            module_html = f.read()
    elif args.cookie:
        print(f"[*] Fetching module list from: {MODULE_LIST_URL}")
        module_html = fetch_html(MODULE_LIST_URL, args.cookie)
    else:
        print("Error: Provide either --cookie or --html-file", file=sys.stderr)
        sys.exit(1)

    # Step 2: Parse modules
    modules = parse_module_list(module_html)
    print(f"[*] Found {len(modules)} layout-enabled modules:\n")

    for i, mod in enumerate(modules, 1):
        print(f"  {i:2d}. {mod['module']:20s} → {mod['displayLabel']}")

    # Step 3: Generate PageLayout.do URLs
    print(f"\n{'='*80}")
    print("PageLayout.do endpoints (Step 2 - get layout IDs):")
    print(f"{'='*80}\n")

    layout_urls = []
    for mod in modules:
        url = get_layout_url(mod["module"], mod["displayLabel"])
        layout_urls.append({"module": mod["module"], "displayLabel": mod["displayLabel"], "url": url})
        print(f"  {mod['module']:20s}: {url}")

    # Step 4: If --full and --cookie, fetch layouts and generate final endpoints
    if args.full and args.cookie:
        print(f"\n{'='*80}")
        print("CustomModule.do endpoints (Step 3 - field details):")
        print(f"{'='*80}\n")

        results = []
        for entry in layout_urls:
            print(f"  [*] Fetching layouts for {entry['module']}...")
            try:
                layout_html = fetch_html(entry["url"], args.cookie)
                layouts = parse_layout_response(layout_html)

                for layout in layouts:
                    field_url = get_field_detail_url(layout["tabId"], layout["layoutId"])
                    result = {
                        "module": entry["module"],
                        "displayLabel": entry["displayLabel"],
                        "layoutId": layout["layoutId"],
                        "layoutName": layout["layoutName"],
                        "tabId": layout["tabId"],
                        "fieldDetailUrl": field_url
                    }
                    results.append(result)
                    print(f"      Layout '{layout['layoutName']}': {field_url}")

            except Exception as e:
                print(f"      ERROR: {e}", file=sys.stderr)

        # Output JSON summary
        output_file = "recruit_field_endpoints.json"
        with open(output_file, "w") as f:
            json.dump(results, f, indent=2)
        print(f"\n[*] Saved {len(results)} endpoints to {output_file}")

    elif not args.full:
        print(f"\n[*] Run with --full --cookie '...' to fetch layout IDs and generate final field-detail endpoints.")


if __name__ == "__main__":
    main()
