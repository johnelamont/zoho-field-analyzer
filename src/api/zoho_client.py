"""
Zoho API Client
Uses Python requests library for HTTP requests.

Credential loading from YAML or plain text files:
  config/{client_name}/{app}.yaml        (preferred)
  config/{client_name}/cookie.txt        (legacy)
"""
import json
import time
import logging
import requests as _requests
from pathlib import Path
from typing import Dict, Any, Optional
from urllib.parse import quote_plus

logger = logging.getLogger(__name__)


class ZohoAPIClient:
    """
    Client for Zoho APIs using Python requests.

    Cookie entries with embedded double quotes (e.g. ZohoMarkRef="...")
    are stripped automatically — they are tracking cookies not needed
    for API authentication.
    """

    def __init__(self, cookie: str, csrf_token: str, org_id: str,
                 static_token: Optional[str] = None,
                 all_headers: Optional[Dict[str, str]] = None,
                 crm_domain: Optional[str] = None,
                 max_retries: int = 3, retry_delay: float = 1.0):
        self.csrf_token = csrf_token.strip()
        self.org_id = org_id.strip()
        self.static_token = static_token.strip() if static_token else None
        self.crm_domain = crm_domain or 'crm.zoho.com'

        # Strip cookie entries that contain embedded double quotes
        self.cookie = self._sanitize_cookie(cookie.strip())
        self.max_retries = max_retries
        self.retry_delay = retry_delay

        # Build request headers
        if all_headers:
            self.base_headers = {k: v for k, v in all_headers.items()
                                 if k.lower() != 'cookie'}
            logger.info(f"Using {len(self.base_headers)} headers from config")
        else:
            self.base_headers = {
                'x-zcsrf-token': self.csrf_token,
                'x-crm-org': self.org_id,
                'x-requested-with': 'XMLHttpRequest',
                'accept': '*/*',
                'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            }
            if self.static_token:
                self.base_headers['x-static-version'] = self.static_token

        # Backward compat: extractors call client.session.get()
        self.session = _SessionCompat(self)

        # Validate
        if not self.csrf_token.startswith('crmcsrfparam=') and \
           not self.csrf_token.startswith('zbcsparam='):
            logger.warning(f"CSRF token has unexpected prefix: {self.csrf_token[:20]}...")

        if 'JSESSIONID' not in self.cookie:
            logger.warning("Cookie missing JSESSIONID")

        logger.info(f"Initialized Zoho API client for org {self.org_id}")
        logger.info(f"Cookie: {len(self.cookie)} chars")

    @staticmethod
    def _sanitize_cookie(cookie: str) -> str:
        """Remove cookie entries that contain embedded double quotes.

        Cookies like ZohoMarkRef="https://..." and ZohoMarkSrc="direct:crm|..."
        contain literal double quotes not needed for API authentication.
        """
        parts = []
        for entry in cookie.split(';'):
            entry = entry.strip()
            if entry and '"' not in entry:
                parts.append(entry)
        return '; '.join(parts)

    def _merge_headers(self, headers: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        """Merge base headers with per-request overrides."""
        merged = {**self.base_headers}
        if headers:
            for name, value in headers.items():
                # Case-insensitive override
                existing_key = None
                for k in merged:
                    if k.lower() == name.lower():
                        existing_key = k
                        break
                if existing_key:
                    del merged[existing_key]
                merged[name] = value
        # Add cookie
        merged['cookie'] = self.cookie
        return merged

    def _classify_status(self, resp: _requests.Response) -> int:
        """Map Zoho response to a meaningful status code.

        Zoho session-cookie endpoints always return HTTP 200 and signal
        errors via a JSON 'code' field.  We translate those to conventional
        HTTP status codes so callers can use the same branching logic.
        """
        status = resp.status_code
        if status != 200:
            return status

        try:
            j = resp.json()
            code = j.get('code', '')
            if code == 'AUTHENTICATION_FAILURE':
                return 401
            elif code == 'INVALID_REQUEST':
                return 400
            elif code == 'INTERNAL_ERROR':
                return 500
            elif 'code' in j and code not in ('SUCCESS', '', 0):
                return 400
        except (ValueError, AttributeError):
            # Not JSON — could be HTML
            text = resp.text[:1000].lower()
            if '<html' in text[:200]:
                if 'login' in text or 'sign in' in text or 'unauthorized' in text:
                    return 401
        return 200

    def get(self, url: str, params: Optional[Dict[str, Any]] = None,
            headers: Optional[Dict[str, str]] = None, **kwargs) -> _requests.Response:
        """Make GET request with retry logic."""
        merged = self._merge_headers(headers)

        for attempt in range(self.max_retries):
            logger.debug(f"GET {url}")

            try:
                resp = _requests.get(url, params=params, headers=merged, timeout=30)
            except _requests.RequestException as e:
                logger.error(f"Request exception: {e}")
                if attempt < self.max_retries - 1:
                    time.sleep(self.retry_delay * (2 ** attempt))
                    continue
                raise

            status = self._classify_status(resp)
            # Patch status_code so callers see our classification
            resp.status_code = status
            logger.debug(f"Status: {status}")

            if status == 200:
                return resp
            elif status == 429:
                wait = self.retry_delay * (2 ** attempt)
                logger.warning(f"Rate limited (429). Waiting {wait}s...")
                time.sleep(wait)
            elif status >= 500:
                wait = self.retry_delay * (2 ** attempt)
                logger.warning(f"Server error ({status}). Waiting {wait}s...")
                time.sleep(wait)
            else:
                logger.error(f"Request failed: {status}")
                return resp

        raise Exception(f"Failed after {self.max_retries} retries")

    def post(self, url: str, data: Optional[Dict[str, Any]] = None,
             json_data: Optional[Dict[str, Any]] = None,
             headers: Optional[Dict[str, str]] = None, **kwargs) -> _requests.Response:
        """Make POST request with retry logic."""
        merged = self._merge_headers(headers)

        for attempt in range(self.max_retries):
            logger.debug(f"POST {url}")

            try:
                resp = _requests.post(url, data=data, json=json_data,
                                      headers=merged, timeout=30)
            except _requests.RequestException as e:
                logger.error(f"Request exception: {e}")
                if attempt < self.max_retries - 1:
                    time.sleep(self.retry_delay * (2 ** attempt))
                    continue
                raise

            status = self._classify_status(resp)
            resp.status_code = status

            if status == 200:
                return resp
            elif status == 429:
                wait = self.retry_delay * (2 ** attempt)
                logger.warning(f"Rate limited. Waiting {wait}s...")
                time.sleep(wait)
            elif status >= 500:
                wait = self.retry_delay * (2 ** attempt)
                logger.warning(f"Server error. Waiting {wait}s...")
                time.sleep(wait)
            else:
                logger.error(f"Request failed: {status}")
                return resp

        raise Exception(f"Failed after {self.max_retries} retries")

    def test_connection(self, test_url: Optional[str] = None) -> bool:
        """Quick connection test. Defaults to CRM modules endpoint."""
        url = test_url or f'https://{self.crm_domain}/crm/v6/settings/modules?status=visible'
        resp = self.get(url)
        if resp.status_code == 200:
            logger.info("Connection test passed")
            return True

        logger.error(f"Connection test failed: {resp.status_code}")
        logger.error(f"Response: {resp.text[:300]}")
        return False


class _SessionCompat:
    """
    Backward compatibility: extractors call client.session.get().
    Routes through the requests-based client.
    """

    def __init__(self, client: ZohoAPIClient):
        self._client = client
        self.cookies = type('obj', (object,), {'__len__': lambda s: 0})()
        self.headers = client.base_headers

    def get(self, url: str, params: Optional[Dict[str, Any]] = None,
            headers: Optional[Dict[str, str]] = None,
            **kwargs) -> _requests.Response:
        return self._client.get(url, params=params, headers=headers)

    def post(self, url: str, data: Optional[Dict[str, Any]] = None,
             json: Optional[Dict[str, Any]] = None,
             **kwargs) -> _requests.Response:
        return self._client.post(url, data=data, json_data=json)


def _load_from_app_yaml(yaml_file: Path) -> Dict[str, str]:
    """Load credentials from per-app YAML file (config/<client>/<app>.yaml)."""
    import yaml
    with open(yaml_file, encoding='utf-8') as f:
        data = yaml.safe_load(f)

    creds = {
        'cookie': data['cookie'],
        'csrf_token': data['csrf_token'],
        'org_id': str(data['org_id']),
    }
    if data.get('static_token'):
        creds['static_token'] = data['static_token']
    if data.get('headers'):
        creds['all_headers'] = data['headers']
    if data.get('crm_domain'):
        creds['crm_domain'] = data['crm_domain']
    if data.get('rate_limiting'):
        creds['rate_limiting'] = data['rate_limiting']

    logger.info(f"Loaded credentials from: {yaml_file}")
    logger.info(f"  cookie: {len(creds['cookie'])} chars")
    if creds.get('all_headers'):
        logger.info(f"  headers: {len(creds['all_headers'])} headers")

    return creds


def load_credentials(client_name: str, config_dir: Path = None,
                     app: str = None) -> Dict[str, str]:
    """
    Load credentials.

    Resolution order:
      1. config/<client>/<app>.yaml        (new per-app YAML)
      2. config/<client>/cookie.txt        (legacy text files)
      3. config/<client>-<app>/cookie.txt  (legacy product-suffixed client)
      4. config/<client>.yaml              (legacy monolithic YAML)
    """
    if config_dir is None:
        config_dir = Path('config')

    # 1. New layout: config/<client>/<app>.yaml
    if app:
        yaml_file = config_dir / client_name / f'{app}.yaml'
        if yaml_file.exists():
            return _load_from_app_yaml(yaml_file)

    # 2. Legacy text files: config/<client>/cookie.txt
    creds_dir = config_dir / client_name
    cookie_file = creds_dir / 'cookie.txt'

    if cookie_file.exists():
        logger.info(f"Loading credentials from: {creds_dir}/")

        creds = {}
        for key, filename, required in [
            ('cookie', 'cookie.txt', True),
            ('csrf_token', 'csrf_token.txt', True),
            ('org_id', 'org_id.txt', True),
            ('static_token', 'static_token.txt', False),
        ]:
            filepath = creds_dir / filename
            if filepath.exists():
                value = filepath.read_text(encoding='utf-8').strip()
                # Strip accidental wrapping quotes
                if len(value) > 2 and \
                   ((value[0] == "'" and value[-1] == "'") or
                    (value[0] == '"' and value[-1] == '"')):
                    value = value[1:-1]
                creds[key] = value
                logger.info(f"  {filename}: {len(value)} chars")
            elif required:
                raise FileNotFoundError(f"Missing: {filepath}")

        # Load all headers if available (saved by save_curl.py)
        headers_file = creds_dir / 'headers.json'
        if headers_file.exists():
            creds['all_headers'] = json.loads(
                headers_file.read_text(encoding='utf-8')
            )
            logger.info(f"  headers.json: {len(creds['all_headers'])} headers")

        # Load CRM domain override (e.g., crmplus.zoho.com)
        domain_file = creds_dir / 'crm_domain.txt'
        if domain_file.exists():
            creds['crm_domain'] = domain_file.read_text(encoding='utf-8').strip()
            logger.info(f"  crm_domain.txt: {creds['crm_domain']}")

        return creds

    # 3. Legacy product-suffixed client: config/<client>-<app>/cookie.txt
    if app and app != 'crm':
        legacy_name = f"{client_name}-{app}"
        legacy_dir = config_dir / legacy_name
        legacy_cookie = legacy_dir / 'cookie.txt'
        if legacy_cookie.exists():
            logger.info(f"Loading credentials from legacy path: {legacy_dir}/")
            return load_credentials(legacy_name, config_dir)

    # 4. Fall back to monolithic YAML
    yaml_file = config_dir / f'{client_name}.yaml'
    if yaml_file.exists():
        logger.info(f"Loading credentials from YAML: {yaml_file}")
        logger.warning("Monolithic YAML is deprecated -- use per-app YAML")

        import yaml
        with open(yaml_file, encoding='utf-8') as f:
            config = yaml.safe_load(f)

        zoho_creds = config.get('zoho_credentials', {})
        return {
            'cookie': zoho_creds.get('cookie', ''),
            'csrf_token': zoho_creds.get('csrf_token', ''),
            'org_id': str(zoho_creds.get('org_id', '')),
            'static_token': zoho_creds.get('static_token'),
        }

    raise FileNotFoundError(
        f"No credentials for '{client_name}' (app={app}).\n"
        f"Run: python save_curl.py {client_name}\n"
        f"Or create: config/{client_name}/{app or 'crm'}.yaml"
    )


def create_client_from_credentials(client_name: str,
                                    config_dir: Path = None,
                                    max_retries: int = 3,
                                    retry_delay: float = 1.0) -> ZohoAPIClient:
    """Create a ZohoAPIClient by loading credentials for a client."""
    creds = load_credentials(client_name, config_dir)

    return ZohoAPIClient(
        cookie=creds['cookie'],
        csrf_token=creds['csrf_token'],
        org_id=creds['org_id'],
        static_token=creds.get('static_token'),
        all_headers=creds.get('all_headers'),
        crm_domain=creds.get('crm_domain'),
        max_retries=max_retries,
        retry_delay=retry_delay,
    )
