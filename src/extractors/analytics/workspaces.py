"""
Zoho Analytics Workspaces Extractor
Extracts workspace metadata, views, data source connectors, and synced fields.

API endpoints:
  1. GET https://analytics.zoho.com/reportsapi/HOMEPAGEINFO
     Returns all workspaces with DBID, name, description.

  2. GET https://analytics.zoho.com/reportsapi/db/{DBID}/VIEWLIST?ZOHO_FOLDERLIST=true&NOCACHE={ts}
     Returns all views (tables, reports, dashboards, pivots, query tables) in a workspace.

  3. GET https://analytics.zoho.com/ZRDataSources.cc?ZDBACTION=FETCHDATASOURCES&DBID={DBID}&SUBREQUEST=XMLHTTP&_ZVER_=101
     Returns HTML listing data source connectors for a workspace.

  4. GET https://analytics.zoho.com/connectorapi/conndbinfoid/{connector_id}/GETCONFIG
     Returns JSON with tables and fields synced from a specific data source.

Credentials: Uses analytics.zoho.com cookies (separate from CRM/Recruit/Flow).
  Capture cURL from Analytics DevTools, save as a separate client:
    python save_curl.py blades-analytics
"""
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging
import time

from ..base import BaseExtractor
from ...api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)

BASE_URL = 'https://analytics.zoho.com'


class _DataSourceHTMLParser(HTMLParser):
    """Parse the FETCHDATASOURCES HTML response to extract connector info."""

    def __init__(self):
        super().__init__()
        self.data_sources = []
        self._current_source = None
        self._in_conn_main_name = False
        self._in_conn_sub_name = False
        self._in_sync_status = False
        self._in_sync_time = False

    def handle_data(self, data):
        if self._current_source is None:
            return
        text = data.strip()
        if not text:
            return

        if self._in_sync_status:
            self._current_source['sync_status'] = text
        elif self._in_sync_time:
            self._current_source['last_sync'] = text

    def handle_endtag(self, tag):
        self._in_sync_status = False
        self._in_sync_time = False

    def close(self):
        """Override close to flush the last data source."""
        super().close()
        if self._current_source and self._current_source.get('connector_id'):
            self.data_sources.append(self._current_source)
            self._current_source = None

    def _maybe_commit_source(self):
        """Commit the current source to the list if it has data."""
        if self._current_source and self._current_source.get('connector_id'):
            self.data_sources.append(self._current_source)

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)

        # Each data source is a div.data with an id like "newzohocrm_1709574000000075066"
        if tag == 'div' and 'data' in attr_dict.get('class', '').split():
            div_id = attr_dict.get('id', '')
            if '_' in div_id:
                # Commit previous source before starting new one
                self._maybe_commit_source()
                parts = div_id.rsplit('_', 1)
                self._current_source = {
                    'connector_type': parts[0],
                    'connector_id': parts[1],
                    'name': '',
                    'account': '',
                    'sync_status': '',
                    'last_sync': '',
                }
                return

        if self._current_source is None:
            return

        # ConnMainName: <a id="ConnMainName" tip="Zoho CRM">
        if tag == 'a' and attr_dict.get('id') == 'ConnMainName':
            self._current_source['name'] = attr_dict.get('tip', '').strip()

        # ConnSubName: <span id="ConnSubName" tip="Blades Group">
        if tag == 'span' and attr_dict.get('id') == 'ConnSubName':
            self._current_source['account'] = attr_dict.get('tip', '').strip()

        # Sync status: <span id="{id}_syncstatus">
        if tag == 'span' and attr_dict.get('id', '').endswith('_syncstatus'):
            self._in_sync_status = True

        # Last sync time: <span id="{id}_connLFTime">
        if tag == 'span' and attr_dict.get('id', '').endswith('_connLFTime'):
            self._in_sync_time = True


class AnalyticsWorkspacesExtractor(BaseExtractor):
    """Extract workspace metadata, views, data sources, and fields from Zoho Analytics"""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str,
                 rate_limit_config: Optional[Dict[str, Any]] = None):
        super().__init__(client, output_dir, client_name)
        self.workspaces_dir = output_dir / 'analytics_workspaces'
        self.workspaces_dir.mkdir(exist_ok=True)

        self.rate_limit_config = rate_limit_config or {}
        self.base_delay = self.rate_limit_config.get('base_delay', 1.0)

    def get_extractor_name(self) -> str:
        return "analytics_workspaces"

    # ------------------------------------------------------------------
    # Endpoint 1: HOMEPAGEINFO
    # ------------------------------------------------------------------

    def get_all_workspaces(self) -> List[Dict[str, Any]]:
        """Fetch all Analytics workspaces via HOMEPAGEINFO."""
        logger.info("Fetching all Analytics workspaces...")

        url = f'{BASE_URL}/reportsapi/HOMEPAGEINFO'

        try:
            response = self.client.session.get(url)

            if response.status_code != 200:
                logger.error(f"Error fetching workspaces: {response.status_code}")
                if response.text and '<html' in response.text[:200].lower():
                    logger.error("Got HTML response -- credentials likely expired")
                else:
                    logger.error(f"Response: {response.text[:500]}")
                return []

            data = response.json()

            if data.get('status') != 'success':
                logger.error(f"API returned non-success status: {data.get('status')}")
                return []

            db_list = data.get('data', {}).get('DBLIST', {})
            keys = db_list.get('key', [])
            values = db_list.get('values', [])

            workspaces = []
            for row in values:
                ws = dict(zip(keys, row))
                workspaces.append(ws)

            logger.info(f"Found {len(workspaces)} workspaces")
            return workspaces

        except Exception as e:
            logger.error(f"Exception fetching workspaces: {e}")
            return []

    # ------------------------------------------------------------------
    # Endpoint 2: VIEWLIST
    # ------------------------------------------------------------------

    def get_workspace_views(self, dbid: str) -> Dict[str, Any]:
        """Fetch all views for a workspace via VIEWLIST."""
        nocache = str(int(time.time() * 1000))
        url = f'{BASE_URL}/reportsapi/db/{dbid}/VIEWLIST'
        params = {
            'ZOHO_FOLDERLIST': 'true',
            'NOCACHE': nocache,
        }

        try:
            response = self.client.session.get(url, params=params)

            if response.status_code != 200:
                logger.warning(f"  Error fetching views for workspace {dbid}: {response.status_code}")
                return {}

            data = response.json()

            if data.get('status') != 'success':
                logger.warning(f"  VIEWLIST non-success for {dbid}: {data.get('status')}")
                return {}

            view_data = data.get('data', {})
            keys = view_data.get('viewListKey', [])
            values = view_data.get('viewListValues', [])
            folder_list = view_data.get('folderList', [])

            # Parse views into dicts
            views = [dict(zip(keys, row)) for row in values]

            # Organize by type
            type_map = {
                'Table': 'tables',
                'QueryTable': 'query_tables',
                'AnalysisView': 'reports',
                'Pivot': 'pivots',
                'Dashboard': 'dashboards',
            }

            organized = {category: [] for category in type_map.values()}

            for view in views:
                view_type = view.get('VIEW_TYPE', '')
                category = type_map.get(view_type, 'reports')
                organized[category].append({
                    'view_id': view.get('VIEW_ID'),
                    'name': view.get('VIEW_NAME'),
                    'type': view_type,
                    'parent_id': view.get('PARENT_ID'),
                    'description': view.get('VIEW_DESC', ''),
                    'folder_id': view.get('FOLD_ID'),
                    'created': view.get('VIEW_CREATE_TIME', '').strip(),
                    'is_system_table': view.get('IS_SYSTEM_TABLE', False),
                })

            # Parse folders
            folders = []
            if folder_list:
                folder_keys = folder_list[0] if folder_list else []
                for row in folder_list[1:]:
                    if isinstance(row, list):
                        folders.append(dict(zip(folder_keys, row)))

            return {
                'views': organized,
                'folders': folders,
                'total_views': len(views),
            }

        except Exception as e:
            logger.warning(f"  Exception fetching views for {dbid}: {e}")
            return {}

    # ------------------------------------------------------------------
    # Endpoint 3: FETCHDATASOURCES (HTML)
    # ------------------------------------------------------------------

    def get_data_sources(self, dbid: str) -> List[Dict[str, Any]]:
        """Fetch data source connectors for a workspace (HTML response)."""
        url = f'{BASE_URL}/ZRDataSources.cc'
        params = {
            'ZDBACTION': 'FETCHDATASOURCES',
            'DBID': dbid,
            'SUBREQUEST': 'XMLHTTP',
            '_ZVER_': '101',
        }

        try:
            response = self.client.session.get(url, params=params)

            if response.status_code != 200:
                logger.warning(f"  Error fetching data sources for {dbid}: {response.status_code}")
                return []

            parser = _DataSourceHTMLParser()
            parser.feed(response.text)
            parser.close()

            logger.info(f"  Found {len(parser.data_sources)} data sources")
            return parser.data_sources

        except Exception as e:
            logger.warning(f"  Exception fetching data sources for {dbid}: {e}")
            return []

    # ------------------------------------------------------------------
    # Endpoint 4: GETCONFIG (tables & fields per connector)
    # ------------------------------------------------------------------

    def get_connector_config(self, connector_id: str) -> List[Dict[str, Any]]:
        """Fetch tables and fields for a data source connector."""
        url = f'{BASE_URL}/connectorapi/conndbinfoid/{connector_id}/GETCONFIG'

        try:
            response = self.client.session.get(url)

            if response.status_code != 200:
                logger.warning(f"    GETCONFIG failed for connector {connector_id}: {response.status_code}")
                return []

            data = response.json()

            if data.get('status') != 'success':
                logger.warning(f"    GETCONFIG non-success for {connector_id}: {data.get('status')}")
                return []

            return data.get('data', {}).get('selected_modsandfields', [])

        except Exception as e:
            logger.warning(f"    Exception in GETCONFIG for {connector_id}: {e}")
            return []

    # ------------------------------------------------------------------
    # Main extraction
    # ------------------------------------------------------------------

    def extract(self) -> Dict[str, Any]:
        """Extract all Analytics workspaces, views, data sources, and fields."""

        workspaces = self.get_all_workspaces()
        self.stats['total'] = len(workspaces)

        if not workspaces:
            logger.warning("No workspaces found!")
            return {'status': 'no_data', 'stats': self.stats}

        # Save workspace index
        index_data = []
        for ws in workspaces:
            index_data.append({
                'name': ws.get('DBNAME'),
                'dbid': ws.get('DBID'),
                'description': ws.get('DBDESC', ''),
                'created': ws.get('CREATED_TIME', '').strip(),
                'owner': ws.get('OWNER_EMAILID', ''),
                'org_id': ws.get('ZSOID'),
            })

        self.save_json(index_data, 'analytics_workspaces/analytics_workspaces_index.json')
        logger.info(f"Saved workspace index ({len(index_data)} workspaces)")

        failed_items = []
        all_workspace_data = []

        for i, ws in enumerate(workspaces, 1):
            ws_name = ws.get('DBNAME', 'Unknown')
            dbid = ws.get('DBID')

            if not dbid:
                logger.warning(f"[{i}/{len(workspaces)}] Skipping workspace with no DBID: {ws_name}")
                self.stats['failed'] += 1
                continue

            logger.info(f"[{i}/{len(workspaces)}] Processing workspace: {ws_name} (DBID: {dbid})")

            try:
                # 2a. Get views
                view_result = self.get_workspace_views(dbid)

                if view_result:
                    views = view_result.get('views', {})
                    counts = {k: len(v) for k, v in views.items()}
                    logger.info(f"  Views: {counts}")
                else:
                    view_result = {'views': {}, 'folders': [], 'total_views': 0}

                # 2b. Get data sources (HTML parse)
                data_sources = self.get_data_sources(dbid)

                # 2c. For each data source, get tables & fields
                for ds in data_sources:
                    connector_id = ds.get('connector_id')
                    ds_name = ds.get('name', 'Unknown')

                    if not connector_id:
                        continue

                    logger.info(f"    Fetching fields for: {ds_name} ({ds.get('connector_type')})")
                    tables_and_fields = self.get_connector_config(connector_id)

                    if tables_and_fields:
                        ds['tables_and_fields'] = tables_and_fields
                        total_fields = sum(len(t.get('fields', [])) for t in tables_and_fields)
                        logger.info(f"      {len(tables_and_fields)} tables, {total_fields} fields")
                    else:
                        ds['tables_and_fields'] = []
                        logger.info(f"      No field data available")

                    time.sleep(self.base_delay)

                # Build workspace output
                workspace_output = {
                    'workspace': {
                        'name': ws_name,
                        'dbid': dbid,
                        'description': ws.get('DBDESC', ''),
                        'created': ws.get('CREATED_TIME', '').strip(),
                        'owner': ws.get('OWNER_EMAILID', ''),
                        'org_id': ws.get('ZSOID'),
                    },
                    'views': view_result.get('views', {}),
                    'folders': view_result.get('folders', []),
                    'total_views': view_result.get('total_views', 0),
                    'data_sources': data_sources,
                }

                # Save per-workspace file
                safe_name = self.sanitize_filename(ws_name)
                filename = f"{safe_name}_{dbid}.json"
                self.save_json(workspace_output, f'analytics_workspaces/{filename}')

                all_workspace_data.append({
                    'name': ws_name,
                    'dbid': dbid,
                    'total_views': view_result.get('total_views', 0),
                    'data_source_count': len(data_sources),
                    'filename': filename,
                })

                self.stats['successful'] += 1
                logger.info(f"  [OK] Saved {filename}")

            except Exception as e:
                reason = str(e)
                logger.error(f"  [FAIL] {reason}")
                failed_items.append({
                    'name': ws_name,
                    'id': dbid,
                    'reason': reason,
                })
                self.stats['failed'] += 1

            # Delay between workspaces
            if i < len(workspaces):
                time.sleep(self.base_delay)

        if failed_items:
            self.save_failed_log(failed_items)

        return {
            'status': 'success',
            'stats': self.stats,
            'workspaces': all_workspace_data,
            'failed': failed_items,
        }
