"""
Alerts HTML Report Builder

Produces a self-contained HTML table of alerts with columns:
  Source | Category | Name | Details | Where Used | Severity
"""
import logging
from pathlib import Path

from .collector import AlertCollector

logger = logging.getLogger(__name__)


def build_alerts_html(collector: AlertCollector, output_path: Path,
                     client_name: str = "Client") -> Path:
    """Build a self-contained HTML alerts report."""
    alerts = collector.all()
    severity_counts = collector.count_by_severity()
    source_counts = collector.count_by_source()

    # Build the rows
    rows_html = ""
    for a in alerts:
        sev = a.severity.value
        rows_html += (
            f'<tr data-source="{_esc(a.source)}" data-severity="{sev}" data-category="{_esc(a.category)}">'
            f'<td>{_esc(a.source)}</td>'
            f'<td>{_esc(a.category)}</td>'
            f'<td class="name-col">{_esc(a.name)}</td>'
            f'<td class="details-col">{_esc(a.details)}</td>'
            f'<td class="where-col">{_esc(a.where_used)}</td>'
            f'<td><span class="badge sev-{sev}">{sev.title()}</span></td>'
            f'</tr>'
        )

    if not alerts:
        rows_html = '<tr><td colspan="6" style="text-align:center;padding:40px;color:#565f89">No alerts found</td></tr>'

    # Build source filter buttons
    source_filters = ''.join(
        f'<button class="filter-btn" data-filter-type="source" data-value="{_esc(src)}">'
        f'{_esc(src)} <span class="count">{cnt}</span></button>'
        for src, cnt in sorted(source_counts.items())
    )

    html = HTML_TEMPLATE
    html = html.replace('__CLIENT_NAME__', _esc(client_name))
    html = html.replace('__TOTAL_ALERTS__', str(len(alerts)))
    html = html.replace('__CRITICAL_COUNT__', str(severity_counts.get('critical', 0)))
    html = html.replace('__WARNING_COUNT__', str(severity_counts.get('warning', 0)))
    html = html.replace('__INFO_COUNT__', str(severity_counts.get('info', 0)))
    html = html.replace('<!-- __ROWS__ -->', rows_html)
    html = html.replace('<!-- __SOURCE_FILTERS__ -->', source_filters)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding='utf-8')

    size_kb = output_path.stat().st_size / 1024
    logger.info(f"Alerts HTML report: {output_path} ({size_kb:.0f} KB) — {len(alerts)} alert(s)")
    return output_path


def _esc(s: str) -> str:
    if s is None:
        return ''
    return (str(s).replace('&', '&amp;').replace('<', '&lt;')
                  .replace('>', '&gt;').replace('"', '&quot;'))


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Alerts Report - __CLIENT_NAME__</title>
<style>
:root {
  --bg: #1a1b26; --surface: #24283b; --surface2: #292e42;
  --text: #c0caf5; --text-dim: #565f89; --text-bright: #e0e0e0;
  --accent-blue: #5b8af5; --accent-green: #4ecb8d; --accent-orange: #f0a050;
  --accent-red: #e85c5c; --accent-purple: #a78bfa;
  --border: #3b4261;
}
* { margin:0; padding:0; box-sizing:border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: var(--bg); color: var(--text); padding: 0; }

.topbar { background: var(--surface); border-bottom: 1px solid var(--border); padding: 14px 24px; display: flex; align-items: center; justify-content: space-between; }
.topbar-title { font-size: 16px; font-weight: 600; display: flex; align-items: center; gap: 10px; }
.topbar-badge { background: var(--accent-red); color: #fff; padding: 3px 10px; border-radius: 4px; font-size: 11px; font-weight: 700; }

.container { max-width: 1400px; margin: 0 auto; padding: 24px; }

.stat-row { display: flex; gap: 12px; margin-bottom: 20px; flex-wrap: wrap; }
.stat-card { background: var(--surface); border-radius: 8px; padding: 14px 20px; min-width: 140px; }
.stat-card .label { font-size: 11px; text-transform: uppercase; color: var(--text-dim); margin-bottom: 4px; letter-spacing: 0.5px; }
.stat-card .value { font-size: 28px; font-weight: 700; }
.stat-card .value.red { color: var(--accent-red); }
.stat-card .value.orange { color: var(--accent-orange); }
.stat-card .value.blue { color: var(--accent-blue); }

.filter-row { display: flex; gap: 8px; margin-bottom: 16px; flex-wrap: wrap; align-items: center; }
.filter-label { font-size: 12px; color: var(--text-dim); margin-right: 8px; text-transform: uppercase; }
.filter-btn { padding: 5px 12px; border: 1px solid var(--border); border-radius: 16px; background: transparent; color: var(--text-dim); font-size: 12px; cursor: pointer; }
.filter-btn.active { background: var(--accent-blue); color: #fff; border-color: var(--accent-blue); }
.filter-btn .count { background: var(--surface2); color: var(--text-dim); padding: 1px 7px; border-radius: 10px; font-size: 10px; margin-left: 4px; }
.filter-btn.active .count { background: rgba(255,255,255,0.25); color: #fff; }

.search-row { margin-bottom: 16px; }
.search-row input { width: 100%; max-width: 400px; padding: 8px 14px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface); color: var(--text); font-size: 13px; outline: none; }
.search-row input:focus { border-color: var(--accent-blue); }

.alerts-table { width: 100%; border-collapse: collapse; background: var(--surface); border-radius: 8px; overflow: hidden; }
.alerts-table th { text-align: left; padding: 12px 14px; font-size: 11px; text-transform: uppercase; color: var(--text-dim); background: var(--surface2); letter-spacing: 0.5px; cursor: pointer; user-select: none; }
.alerts-table th:hover { color: var(--text-bright); }
.alerts-table td { padding: 12px 14px; border-top: 1px solid var(--border); font-size: 13px; vertical-align: top; }
.alerts-table tr:hover td { background: var(--surface2); }
.name-col { font-weight: 600; }
.details-col { color: var(--text-dim); }
.where-col { color: var(--text-dim); font-size: 12px; }

.badge { display: inline-block; padding: 3px 10px; border-radius: 4px; font-size: 11px; font-weight: 600; text-transform: uppercase; }
.sev-critical { background: rgba(232,92,92,0.2); color: var(--accent-red); }
.sev-warning { background: rgba(240,160,80,0.2); color: var(--accent-orange); }
.sev-info { background: rgba(91,138,245,0.2); color: var(--accent-blue); }
</style>
</head>
<body>

<div class="topbar">
  <div class="topbar-title">
    <span>Alerts Report</span>
    <span class="topbar-badge">__CLIENT_NAME__</span>
  </div>
</div>

<div class="container">
  <div class="stat-row">
    <div class="stat-card"><div class="label">Total Alerts</div><div class="value">__TOTAL_ALERTS__</div></div>
    <div class="stat-card"><div class="label">Critical</div><div class="value red">__CRITICAL_COUNT__</div></div>
    <div class="stat-card"><div class="label">Warning</div><div class="value orange">__WARNING_COUNT__</div></div>
    <div class="stat-card"><div class="label">Info</div><div class="value blue">__INFO_COUNT__</div></div>
  </div>

  <div class="search-row">
    <input type="text" id="searchInput" placeholder="Search alerts...">
  </div>

  <div class="filter-row">
    <span class="filter-label">Source:</span>
    <button class="filter-btn active" data-filter-type="source" data-value="">All</button>
    <!-- __SOURCE_FILTERS__ -->
  </div>

  <div class="filter-row">
    <span class="filter-label">Severity:</span>
    <button class="filter-btn active" data-filter-type="severity" data-value="">All</button>
    <button class="filter-btn" data-filter-type="severity" data-value="critical">Critical</button>
    <button class="filter-btn" data-filter-type="severity" data-value="warning">Warning</button>
    <button class="filter-btn" data-filter-type="severity" data-value="info">Info</button>
  </div>

  <table class="alerts-table" id="alertsTable">
    <thead>
      <tr>
        <th data-sort="source">Source</th>
        <th data-sort="category">Category</th>
        <th data-sort="name">Name</th>
        <th>Details</th>
        <th>Where Used</th>
        <th data-sort="severity">Severity</th>
      </tr>
    </thead>
    <tbody>
      <!-- __ROWS__ -->
    </tbody>
  </table>
</div>

<script>
let filters = { source: '', severity: '' };
const searchInput = document.getElementById('searchInput');
const rows = Array.from(document.querySelectorAll('#alertsTable tbody tr'));

function applyFilters() {
  const searchText = searchInput.value.toLowerCase();
  for (const row of rows) {
    const matchesSource = !filters.source || row.dataset.source === filters.source;
    const matchesSeverity = !filters.severity || row.dataset.severity === filters.severity;
    const matchesSearch = !searchText || row.textContent.toLowerCase().includes(searchText);
    row.style.display = (matchesSource && matchesSeverity && matchesSearch) ? '' : 'none';
  }
}

document.querySelectorAll('.filter-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    const type = btn.dataset.filterType;
    const value = btn.dataset.value;
    filters[type] = value;
    document.querySelectorAll(`.filter-btn[data-filter-type="${type}"]`).forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    applyFilters();
  });
});

searchInput.addEventListener('input', applyFilters);

// Sort on header click
document.querySelectorAll('.alerts-table th[data-sort]').forEach(th => {
  let asc = true;
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    const tbody = document.querySelector('#alertsTable tbody');
    const sorted = Array.from(tbody.querySelectorAll('tr')).sort((a, b) => {
      const av = (a.dataset[key] || a.cells[[...th.parentElement.children].indexOf(th)].textContent).toLowerCase();
      const bv = (b.dataset[key] || b.cells[[...th.parentElement.children].indexOf(th)].textContent).toLowerCase();
      return asc ? av.localeCompare(bv) : bv.localeCompare(av);
    });
    asc = !asc;
    sorted.forEach(r => tbody.appendChild(r));
  });
});
</script>

</body>
</html>"""
