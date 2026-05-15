"""
CRM Email Templates Extractor

List endpoint:
  GET https://<crm-domain>/crm/org<orgId>/Template.do?step=showAllTemplates

Detail endpoint:
  GET https://<crm-domain>/crm/org<orgId>/Template.do?step=editEmailTemplate&emailTemplateId=<id>

Both endpoints return HTML. We parse:
  - The list page for <tr class=" nT_row nT_tempList" templateId="..." folderId="..." folderName="...">
  - The detail page for the template name and the `content = "..."` payload
    inside the JS `function zeeInit()` block.

Content decoding (3 layers):
  1. Strip surrounding quotes, decode the hex-escape encoding (\\xNN) -> JSON string
  2. json.loads -> object with elements.<wrapperN>.html
  3. Walk every 'html' value to find merge fields: ${!Module.Field}, ${Module.Field},
     and similar variants. ZSURVEY tokens are recognized but not treated as
     CRM module fields.

Output:
  data/<client>/raw/crm/templates/<folder_name>/<template_name> - <id>.json
  data/<client>/raw/crm/templates/templates_index.json
"""
import codecs
import html as html_lib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urlparse

from .base import BaseExtractor
from ..api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)


# Match merge fields like ${!Module.Field}, ${Module.Field}, ${Module.Lookup.Field}
# and ${!Module.id}. Captures the dotted path inside.
MERGE_FIELD_RE = re.compile(r'\$\{!?([A-Z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)\}')

# Survey/system tokens we recognize but treat differently
SURVEY_TOKEN_RE = re.compile(r'\$\{(ZSURVEY\.[A-Z_]+(?:###[^}]*)?)\}')


class TemplatesExtractor(BaseExtractor):
    """Extract email templates from Zoho CRM."""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str,
                 rate_limit_config: Optional[Dict[str, Any]] = None):
        super().__init__(client, output_dir, client_name)
        self.templates_dir = output_dir / 'templates'
        self.templates_dir.mkdir(exist_ok=True)

        # Rate limiting config (read from YAML; sensible defaults).
        # The detail endpoint is HTML-rendered server-side and reasonably
        # heavyweight, so we throttle conservatively.
        rl = rate_limit_config or {}
        self.base_delay = float(rl.get('base_delay', 3.0))
        cd = rl.get('cooldown', {})
        self.cooldown_enabled = bool(cd.get('enabled', True))
        self.cooldown_after = int(cd.get('after_requests', 25))
        self.cooldown_duration = int(cd.get('duration', 60))
        self._request_count = 0

    def get_extractor_name(self) -> str:
        return "templates"

    # -- URL builder ---------------------------------------------------------

    def _org_path(self) -> Optional[str]:
        """Find the /org<digits> path segment used by crmplus URLs.

        Pulled from the saved 'referer' header (which usually points to
        the CRM home) or, failing that, from x-crm-org which gives just the
        digits.
        """
        # Prefer x-crm-org (always present, just the digits)
        org_id = self.client.org_id or self.client.base_headers.get('x-crm-org')
        if org_id:
            return f"org{org_id}"
        return None

    def _list_url(self) -> Optional[str]:
        org = self._org_path()
        if not org:
            return None
        return (f"https://{self.client.crm_domain}/crm/{org}/Template.do"
                f"?step=showAllTemplates")

    # step= variants used by different template categories
    _DETAIL_STEPS = (
        ('editEmailTemplate', 'emailTemplateId'),
        ('editTemplate', 'templateId'),
        ('viewTemplate', 'templateId'),
        ('editInventoryTemplate', 'templateId'),
        ('editMailMergeTemplate', 'templateId'),
    )

    def _detail_url(self, template_id: str, step: str = 'editEmailTemplate',
                    id_param: str = 'emailTemplateId') -> Optional[str]:
        org = self._org_path()
        if not org:
            return None
        return (f"https://{self.client.crm_domain}/crm/{org}/Template.do"
                f"?step={step}&{id_param}={template_id}")

    # -- HTML parsers --------------------------------------------------------

    @staticmethod
    def _parse_list_html(html: str) -> List[Dict[str, str]]:
        """Find all <tr class=" nT_row nT_tempList" ...> entries."""
        rows = []
        # Match the opening <tr ...> and capture every attribute we care about
        row_re = re.compile(
            r'<tr\b[^>]*\bclass="[^"]*\bnT_tempList\b[^"]*"[^>]*>',
            re.IGNORECASE
        )
        for m in row_re.finditer(html):
            tag = m.group(0)
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
            template_id = attrs.get('templateId') or attrs.get('templateid')
            if not template_id:
                continue

            folder_name = html_lib.unescape(
                attrs.get('folderName') or attrs.get('foldername') or ''
            )
            entry = {
                'template_id': template_id,
                'folder_id': attrs.get('folderId') or attrs.get('folderid') or '',
                'folder_name': folder_name,
                'category': attrs.get('category', ''),
            }
            rows.append(entry)
        return rows

    @staticmethod
    def _parse_template_name(html: str) -> str:
        """Extract template name from <span ... id='CreateTemptitle'>NAME</span>."""
        m = re.search(
            r'''id=['"]CreateTemptitle['"][^>]*>(.*?)</span>''',
            html, re.IGNORECASE | re.DOTALL
        )
        if m:
            return html_lib.unescape(m.group(1).strip())
        return ''

    @staticmethod
    def _extract_content_payload(html: str) -> Optional[str]:
        """Pull the raw hex-escaped content string from the template detail page.

        The page typically contains:
            var content = "";        // initial empty declaration
            ...
            content = "\\x7B...";    // real assignment
            zce.content = '\\x7B...';// also assigned to a wrapper object

        We collect EVERY assignment to `content` (or known fallbacks) and
        return the longest non-empty one. This avoids capturing the empty
        initial declaration.

        Variable patterns tried (each handles both " and ' quoting):
          1. (zce.|var |bare) content = "..."   (drag-and-drop builder)
          2. messageContent = "..."             (legacy)
          3. emailContent = "..."               (legacy)
          4. mailMessage = "..."                (oldest)
          5. innerContent = "..."               (iframe variant)
          6. <textarea id="emailBody">...</textarea>   (plain HTML body fallback)
        """
        candidates: List[str] = []

        # All variants: optional namespace prefix (zce.) and optional var keyword
        # The capture group works for both " and ' delimited strings.
        var_patterns = [
            r'(?:\bvar\s+)?(?:[\w.]+\.)?content\s*=\s*"((?:\\.|[^"\\])*)"\s*;',
            r"(?:\bvar\s+)?(?:[\w.]+\.)?content\s*=\s*'((?:\\.|[^'\\])*)'\s*;",
            r'\bmessageContent\s*=\s*"((?:\\.|[^"\\])*)"\s*;',
            r'\bemailContent\s*=\s*"((?:\\.|[^"\\])*)"\s*;',
            r'\bmailMessage\s*=\s*"((?:\\.|[^"\\])*)"\s*;',
            r'\binnerContent\s*=\s*"((?:\\.|[^"\\])*)"\s*;',
        ]

        for pattern in var_patterns:
            for m in re.finditer(pattern, html):
                val = m.group(1)
                if val and len(val) > 50:  # skip empty / trivial assignments
                    candidates.append(val)

        if candidates:
            # Pick the longest one — the real template body is far longer
            # than any incidental empty/short assignment
            return max(candidates, key=len)

        # Plain-HTML body fallback: <textarea id="emailBody">...</textarea>
        m = re.search(
            r'<textarea\b[^>]*\b(?:id|name)=["\'](?:emailBody|emailbody|message|body)["\'][^>]*>(.*?)</textarea>',
            html, re.IGNORECASE | re.DOTALL
        )
        if m and m.group(1).strip():
            return m.group(1)

        return None

    # -- Decoder -------------------------------------------------------------

    @staticmethod
    def _decode_hex_escapes(s: str) -> str:
        """Apply Python's unicode_escape codec, which handles \\xNN and \\uNNNN."""
        return codecs.decode(s, 'unicode_escape')

    @staticmethod
    def _walk_html_strings(obj: Any, out: List[str]):
        """Collect every value at key 'html' anywhere in the parsed JSON."""
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == 'html' and isinstance(v, str):
                    out.append(v)
                else:
                    TemplatesExtractor._walk_html_strings(v, out)
        elif isinstance(obj, list):
            for item in obj:
                TemplatesExtractor._walk_html_strings(item, out)

    @staticmethod
    def _walk_button_tokens(obj: Any, out: List[str]):
        """Survey buttons store tokens under data_name / data_id / href."""
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ('data_name', 'data_id', 'href') and isinstance(v, str):
                    out.append(v)
                else:
                    TemplatesExtractor._walk_button_tokens(v, out)
        elif isinstance(obj, list):
            for item in obj:
                TemplatesExtractor._walk_button_tokens(item, out)

    # -- Field extraction ----------------------------------------------------

    @staticmethod
    def _extract_field_refs(text: str) -> List[Dict[str, str]]:
        """Find every ${!Module.Field} merge token in a string.

        Returns list of dicts with module, path, field, is_lookup.
        """
        refs = []
        seen = set()
        for m in MERGE_FIELD_RE.finditer(text):
            path = m.group(1)
            parts = path.split('.')
            if len(parts) < 2:
                continue
            module = parts[0]
            # Skip system tokens that look like merge fields
            if module in ('ZSURVEY', 'ZBOOKING', 'CRMUSER', 'USER', 'ORG'):
                continue
            field = parts[-1]
            is_lookup = len(parts) > 2
            key = (module, path)
            if key in seen:
                continue
            seen.add(key)
            refs.append({
                'module': module,
                'field': field,
                'path': path,
                'is_lookup': is_lookup,
            })
        return refs

    @staticmethod
    def _extract_survey_tokens(text: str) -> List[str]:
        """Find ZSURVEY tokens for diagnostic purposes."""
        return list({m.group(1) for m in SURVEY_TOKEN_RE.finditer(text)})

    # -- Main extraction loop ------------------------------------------------

    def _throttle(self):
        """Sleep base_delay before every request and trigger a cooldown
        every N requests."""
        if self.cooldown_enabled and self._request_count > 0 \
                and self._request_count % self.cooldown_after == 0:
            logger.info(f"  Cooldown: pausing {self.cooldown_duration}s "
                        f"after {self._request_count} requests...")
            time.sleep(self.cooldown_duration)
        elif self.base_delay > 0:
            time.sleep(self.base_delay)

    def _fetch(self, url: str, *, log_errors: bool = True,
               throttle: bool = True) -> Optional[str]:
        """Single GET — does NOT retry. Returns the body text on 200, or
        the response body even on non-200 so the caller can detect Zoho's
        HTML error pages (which are served with 200) without triggering
        the API client's 5xx retry loop.

        Throttles before every request unless `throttle=False`.
        """
        if throttle:
            self._throttle()
            self._request_count += 1

        import requests
        merged_headers = self.client._merge_headers() if hasattr(self.client, '_merge_headers') else None
        try:
            if merged_headers is not None:
                resp = requests.get(url, headers=merged_headers, timeout=30)
            else:
                resp = self.client.session.get(url)
        except Exception as e:
            if log_errors:
                logger.warning(f"  Request error: {e}")
            return None

        body = resp.text or ''
        if resp.status_code != 200:
            if log_errors:
                logger.debug(f"  HTTP {resp.status_code} for {url}")
            return None
        return body

    def extract(self) -> Dict[str, Any]:
        list_url = self._list_url()
        if not list_url:
            logger.error("Could not build templates list URL "
                         "(missing org_id / x-crm-org)")
            return {'status': 'error', 'stats': self.stats}

        if self.cooldown_enabled:
            logger.info(f"Rate limiting: {self.base_delay}s between requests, "
                         f"cooldown {self.cooldown_duration}s every "
                         f"{self.cooldown_after} requests")
        else:
            logger.info(f"Rate limiting: {self.base_delay}s between requests "
                         f"(cooldown disabled)")

        logger.info(f"Fetching template list...")
        list_html = self._fetch(list_url, throttle=False)
        if not list_html:
            return {'status': 'error', 'stats': self.stats}

        # Save raw list HTML for archival
        (self.templates_dir / '_list.html').write_text(list_html, encoding='utf-8')

        rows = self._parse_list_html(list_html)
        self.stats['total'] = len(rows)
        logger.info(f"Found {len(rows)} templates in list")

        if not rows:
            logger.warning("No template rows parsed — list page format may have changed")
            return {'status': 'no_data', 'stats': self.stats}

        index_entries = []

        for i, row in enumerate(rows, 1):
            tid = row['template_id']
            folder = row['folder_name'] or 'Uncategorized'
            logger.info(f"[{i}/{len(rows)}] Template {tid} ({folder})")

            # Primary: editEmailTemplate. Only fall back to other step values
            # if the primary returned an HTML error page (200 with the Zoho
            # error template in the body) — not if it returned a network
            # error or non-200 (those are session/server problems, not URL
            # mismatches, and retrying with different steps won't fix them).
            detail_url = self._detail_url(tid)
            detail_html = self._fetch(detail_url, log_errors=False)

            primary_failed_with_error_page = (
                detail_html is not None
                and 'Zoho CRM - Error' in detail_html[:500]
            )

            if primary_failed_with_error_page:
                logger.info(f"  editEmailTemplate returned error page — "
                            f"trying alternates")
                detail_html = None
                tried = ['editEmailTemplate']
                for step, id_param in self._DETAIL_STEPS[1:]:
                    candidate_url = self._detail_url(tid, step, id_param)
                    if not candidate_url:
                        continue
                    tried.append(step)
                    resp_text = self._fetch(candidate_url, log_errors=False)
                    if resp_text and 'Zoho CRM - Error' not in resp_text[:500]:
                        detail_html = resp_text
                        detail_url = candidate_url
                        logger.info(f"  Used step={step}")
                        break
                if not detail_html:
                    logger.warning(f"  No working detail URL after trying: "
                                   f"{', '.join(tried)}")
                    self.stats['failed'] += 1
                    continue
            elif detail_html is None:
                logger.warning(f"  Detail fetch failed (network/server)")
                self.stats['failed'] += 1
                continue

            template_name = self._parse_template_name(detail_html) or f'template_{tid}'
            raw_content = self._extract_content_payload(detail_html)

            decoded_text = ''
            decoded_obj: Any = None
            html_blocks: List[str] = []
            button_tokens: List[str] = []
            if raw_content:
                # Try hex/unicode-escape decode first
                try:
                    decoded_text = self._decode_hex_escapes(raw_content)
                except Exception:
                    decoded_text = raw_content

                # Decoded content can be:
                #   (a) JSON (drag-and-drop builder) — parse and walk
                #   (b) plain HTML (legacy templates) — treat the whole
                #       string as one html_block for field-ref scanning
                stripped = decoded_text.lstrip()
                if stripped.startswith('{'):
                    try:
                        decoded_obj = json.loads(decoded_text)
                    except json.JSONDecodeError as e:
                        logger.warning(f"  JSON parse of decoded content failed: {e}")
                if decoded_obj is not None:
                    self._walk_html_strings(decoded_obj, html_blocks)
                    self._walk_button_tokens(decoded_obj, button_tokens)
                else:
                    # Plain HTML / fallback — scan the entire decoded text
                    html_blocks.append(decoded_text)
            else:
                logger.warning(f"  No content payload found in detail HTML")

            # Run merge-field detection across all HTML blocks AND button tokens
            # Also unescape HTML entities so &#36; / &#123; etc. become $/{ before regex
            search_text = '\n'.join(html_blocks + button_tokens)
            search_text = html_lib.unescape(search_text)
            field_refs = self._extract_field_refs(search_text) if search_text else []
            survey_tokens = self._extract_survey_tokens(search_text) if search_text else []

            # Determine primary module = most-referenced module
            module_counts: Dict[str, int] = {}
            for ref in field_refs:
                module_counts[ref['module']] = module_counts.get(ref['module'], 0) + 1
            primary_module = max(module_counts, key=module_counts.get) if module_counts else ''

            payload = {
                'id': tid,
                'name': template_name,
                'folder_id': row['folder_id'],
                'folder_name': folder,
                'category': row['category'],
                'primary_module': primary_module,
                'modules_referenced': sorted(module_counts.keys()),
                'fields': field_refs,
                'survey_tokens': survey_tokens,
                'html_blocks': html_blocks,
                'decoded_content': decoded_obj,
                'detail_url': detail_url,
            }

            # File path: templates/<folder>/<name> - <id>.json
            safe_folder = self.sanitize_filename(folder)
            safe_name = self.sanitize_filename(template_name)
            (self.templates_dir / safe_folder).mkdir(parents=True, exist_ok=True)
            rel_path = f"templates/{safe_folder}/{safe_name} - {tid}.json"
            self.save_json(payload, rel_path)

            # Also save the raw detail HTML alongside the JSON for inspection
            html_path = self.templates_dir / safe_folder / f"{safe_name} - {tid}.html"
            try:
                html_path.write_text(detail_html, encoding='utf-8')
            except Exception as e:
                logger.warning(f"  Could not save raw detail HTML: {e}")

            index_entries.append({
                'id': tid,
                'name': template_name,
                'folder_name': folder,
                'primary_module': primary_module,
                'field_count': len(field_refs),
                'filename': rel_path,
            })
            self.stats['successful'] += 1

        # Save index
        self.save_json({
            'templates': index_entries,
            'summary': {
                'total': len(rows),
                'successful': self.stats['successful'],
                'failed': self.stats['failed'],
            },
        }, 'templates/templates_index.json')

        logger.info("=" * 60)
        logger.info("EXTRACTION SUMMARY")
        logger.info("=" * 60)
        logger.info(f"Templates found: {len(rows)}")
        logger.info(f"Successfully extracted: {self.stats['successful']}")
        logger.info(f"Failed: {self.stats['failed']}")

        return {
            'status': 'success',
            'stats': self.stats,
            'templates': index_entries,
        }
