"""
Diff Report Writers

Produces two artifacts from a DiffSummary:
  - HTML (interactive, self-contained, click-to-compare)
  - Markdown (clean exec summary, paste-into-email friendly)
"""
import csv
import difflib
import json
import logging
from pathlib import Path
from typing import Optional

from .engine import DiffSummary, ChangeType, VOLATILE_KEYS

logger = logging.getLogger(__name__)

# Files larger than this are not embedded in the HTML to keep the report
# from ballooning. The viewer shows a placeholder instead.
MAX_EMBED_BYTES = 500_000  # 500 KB per file


def _esc(s: str) -> str:
    if s is None:
        return ''
    return (str(s).replace('&', '&amp;').replace('<', '&lt;')
                  .replace('>', '&gt;').replace('"', '&quot;'))


def write_audit_csv(summary: DiffSummary, output_path: Path) -> Optional[Path]:
    """Write audit-trail-only changes to a CSV.

    Captures things like modified_by / last_executed_time that aren't
    structural changes but are useful proof-of-work artifacts.
    Returns None if no audit changes were found.
    """
    if not summary.audit_changes:
        return None
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['category', 'path', 'key', 'old_value', 'new_value'])
        for ac in summary.audit_changes:
            w.writerow([ac.category, ac.path, ac.key, ac.old_value, ac.new_value])
    logger.info(f"Audit CSV: {output_path} ({len(summary.audit_changes)} row(s))")
    return output_path


def write_markdown(summary: DiffSummary, output_path: Path) -> Path:
    """Write a markdown exec summary."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    lines = []
    lines.append(f"# Extraction Diff Report")
    lines.append('')
    lines.append(f"**Client:** {summary.client}  ")
    lines.append(f"**App:** {summary.app}  ")
    lines.append(f"**From:** `{summary.from_label}`  ")
    lines.append(f"**To:** `{summary.to_label}`")
    lines.append('')
    lines.append('## Summary')
    lines.append('')
    lines.append(f"- **Added:** {len(summary.added())} file(s)")
    lines.append(f"- **Removed:** {len(summary.removed())} file(s)")
    lines.append(f"- **Modified:** {len(summary.modified())} file(s)")
    lines.append(f"- **Total changes:** {len(summary.diffs)}")
    lines.append('')

    by_cat = summary.by_category()
    if by_cat:
        lines.append('## Changes by Category')
        lines.append('')
        lines.append('| Category | Added | Removed | Modified | Total |')
        lines.append('|---|---:|---:|---:|---:|')
        for cat in sorted(by_cat):
            items = by_cat[cat]
            a = sum(1 for d in items if d.change_type is ChangeType.ADDED)
            r = sum(1 for d in items if d.change_type is ChangeType.REMOVED)
            m = sum(1 for d in items if d.change_type is ChangeType.MODIFIED)
            total = a + r + m
            if total == 0:
                # category contains only audit-only changes — skip in the visible table
                continue
            lines.append(f"| {cat} | {a} | {r} | {m} | {total} |")
        lines.append('')

    if summary.audit_changes:
        lines.append('## Audit Trail Changes')
        lines.append('')
        lines.append(f"{len(summary.audit_changes)} audit-trail change(s) "
                     "(modified_by / last_executed_time) captured separately in `audit.csv`.")
        lines.append('')

    if summary.added():
        lines.append('## Added Files')
        lines.append('')
        for d in summary.added():
            lines.append(f"- `{d.path}`")
        lines.append('')

    if summary.removed():
        lines.append('## Removed Files')
        lines.append('')
        for d in summary.removed():
            lines.append(f"- `{d.path}`")
        lines.append('')

    if summary.modified():
        lines.append('## Modified Files')
        lines.append('')
        for d in summary.modified():
            lines.append(f"- `{d.path}`")
        lines.append('')

    output_path.write_text('\n'.join(lines), encoding='utf-8')
    logger.info(f"Markdown: {output_path}")
    return output_path


def _strip_volatile_recursive(obj):
    """Drop volatile keys so the prettified JSON shown to the user matches
    the same semantics used by the diff engine."""
    if isinstance(obj, dict):
        return {k: _strip_volatile_recursive(v) for k, v in obj.items()
                if k not in VOLATILE_KEYS}
    if isinstance(obj, list):
        return [_strip_volatile_recursive(item) for item in obj]
    return obj


def _normalize_for_display(file_path: Optional[Path]) -> str:
    """Read a file as the canonical display form: pretty-printed JSON
    (with volatile keys stripped) or the raw text otherwise."""
    if file_path is None or not file_path.exists():
        return ''
    if file_path.suffix.lower() == '.json':
        try:
            data = json.loads(file_path.read_text(encoding='utf-8'))
            stripped = _strip_volatile_recursive(data)
            return json.dumps(stripped, indent=2, sort_keys=True, ensure_ascii=False)
        except (json.JSONDecodeError, UnicodeDecodeError):
            pass
    try:
        return file_path.read_text(encoding='utf-8')
    except UnicodeDecodeError:
        return file_path.read_bytes().decode('utf-8', errors='replace')


def _build_unified_diff(old_text: str, new_text: str,
                       from_label: str, to_label: str, path: str) -> str:
    """Produce a git-style unified diff."""
    old_lines = old_text.splitlines(keepends=False)
    new_lines = new_text.splitlines(keepends=False)
    diff = difflib.unified_diff(
        old_lines, new_lines,
        fromfile=f'{from_label}/{path}',
        tofile=f'{to_label}/{path}',
        lineterm='', n=3,
    )
    return '\n'.join(diff)


def _resolve_file(root: Path, rel_path: str) -> Optional[Path]:
    p = root / rel_path
    return p if p.exists() else None


def _build_file_payload(diff, from_root: Path, to_root: Path,
                       from_label: str, to_label: str) -> dict:
    """Build the lazy-loadable file payload for one diff entry."""
    payload = {
        'path': diff.path,
        'change_type': diff.change_type.value,
        'category': diff.category,
        'old': '',
        'new': '',
        'unified': '',
        'truncated': False,
    }

    old_path = _resolve_file(from_root, diff.path) if diff.change_type != ChangeType.ADDED else None
    new_path = _resolve_file(to_root, diff.path) if diff.change_type != ChangeType.REMOVED else None

    # Bail out cleanly on huge files
    too_big = False
    if old_path and old_path.stat().st_size > MAX_EMBED_BYTES:
        too_big = True
    if new_path and new_path.stat().st_size > MAX_EMBED_BYTES:
        too_big = True
    if too_big:
        payload['truncated'] = True
        return payload

    old_text = _normalize_for_display(old_path)
    new_text = _normalize_for_display(new_path)
    payload['old'] = old_text
    payload['new'] = new_text

    if diff.change_type is ChangeType.MODIFIED:
        payload['unified'] = _build_unified_diff(
            old_text, new_text, from_label, to_label, diff.path)

    return payload


def write_html(summary: DiffSummary, output_path: Path,
              from_root: Path, to_root: Path) -> Path:
    """Write an interactive HTML report with click-to-compare viewer."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Visible diffs only — exclude audit-only changes
    visible = [d for d in summary.diffs if d.change_type is not ChangeType.AUDIT_ONLY]
    by_cat: dict = {}
    for d in visible:
        by_cat.setdefault(d.category or 'other', []).append(d)

    cat_summary_rows = ''
    for cat in sorted(by_cat):
        items = by_cat[cat]
        a = sum(1 for d in items if d.change_type is ChangeType.ADDED)
        r = sum(1 for d in items if d.change_type is ChangeType.REMOVED)
        m = sum(1 for d in items if d.change_type is ChangeType.MODIFIED)
        cat_summary_rows += (
            f'<tr><td>{_esc(cat)}</td>'
            f'<td class="num add">{a}</td>'
            f'<td class="num rem">{r}</td>'
            f'<td class="num mod">{m}</td>'
            f'<td class="num">{a + r + m}</td></tr>'
        )

    # Build the file payload (only for visible diffs)
    file_payloads = []
    file_rows = ''
    for idx, d in enumerate(visible):
        ct = d.change_type.value
        file_payloads.append(_build_file_payload(d, from_root, to_root,
                                                summary.from_label, summary.to_label))
        file_rows += (
            f'<tr data-change="{ct}" data-category="{_esc(d.category)}" '
            f'data-idx="{idx}" class="file-row">'
            f'<td><span class="badge badge-{ct}">{ct.upper()}</span></td>'
            f'<td>{_esc(d.category)}</td>'
            f'<td class="path">{_esc(d.path)}</td>'
            f'</tr>'
        )

    cat_filter_btns = ''.join(
        f'<button class="filter-btn" data-filter-type="category" data-value="{_esc(c)}">{_esc(c)} <span class="count">{len(by_cat[c])}</span></button>'
        for c in sorted(by_cat)
    )

    files_json = json.dumps(file_payloads, separators=(',', ':'))

    audit_count = len(summary.audit_changes)
    audit_notice = ''
    if audit_count:
        audit_notice = (
            f'<p style="color:var(--text-dim); font-size:12px; margin-top:8px">'
            f'{audit_count} audit-trail change(s) (e.g. <code>modified_by</code>, '
            f'<code>last_executed_time</code>) excluded from this view — see '
            f'<code>audit.csv</code> in this folder.</p>'
        )

    html = HTML_TEMPLATE
    html = html.replace('__CLIENT__', _esc(summary.client))
    html = html.replace('__APP__', _esc(summary.app))
    html = html.replace('__FROM__', _esc(summary.from_label))
    html = html.replace('__TO__', _esc(summary.to_label))
    html = html.replace('__ADDED__', str(len(summary.added())))
    html = html.replace('__REMOVED__', str(len(summary.removed())))
    html = html.replace('__MODIFIED__', str(len(summary.modified())))
    html = html.replace('__TOTAL__', str(len(visible)))
    html = html.replace('<!-- __AUDIT_NOTICE__ -->', audit_notice)
    html = html.replace('<!-- __CAT_SUMMARY_ROWS__ -->', cat_summary_rows)
    html = html.replace('<!-- __FILE_ROWS__ -->', file_rows)
    html = html.replace('<!-- __CAT_FILTERS__ -->', cat_filter_btns)
    html = html.replace('// __FILES_JSON__', f'window.FILES = {files_json};')

    output_path.write_text(html, encoding='utf-8')
    logger.info(f"HTML: {output_path}")
    return output_path


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Diff Report - __CLIENT__ / __APP__</title>
<style>
:root {
  --bg: #1a1b26; --surface: #24283b; --surface2: #292e42;
  --text: #c0caf5; --text-dim: #565f89; --text-bright: #e0e0e0;
  --border: #3b4261;
  --add: #4ecb8d; --rem: #e85c5c; --mod: #f0a050; --info: #5b8af5;
}
* { margin:0; padding:0; box-sizing:border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: var(--bg); color: var(--text); }

.topbar { background: var(--surface); border-bottom: 1px solid var(--border); padding: 14px 24px; display: flex; justify-content: space-between; align-items: center; }
.topbar-title { font-size: 16px; font-weight: 600; }
.topbar-meta { font-size: 13px; color: var(--text-dim); }
.topbar-meta span { color: var(--text-bright); font-weight: 600; }

.container { max-width: 1400px; margin: 0 auto; padding: 24px; }

.stat-row { display: flex; gap: 12px; margin-bottom: 24px; flex-wrap: wrap; }
.stat-card { background: var(--surface); border-radius: 8px; padding: 14px 20px; min-width: 140px; }
.stat-card .label { font-size: 11px; text-transform: uppercase; color: var(--text-dim); margin-bottom: 4px; letter-spacing: 0.5px; }
.stat-card .value { font-size: 28px; font-weight: 700; }
.stat-card .value.add { color: var(--add); }
.stat-card .value.rem { color: var(--rem); }
.stat-card .value.mod { color: var(--mod); }

h2 { font-size: 14px; text-transform: uppercase; color: var(--text-dim); letter-spacing: 1px; margin: 24px 0 12px; }

.cat-table, .file-table { width: 100%; border-collapse: collapse; background: var(--surface); border-radius: 8px; overflow: hidden; }
.cat-table th, .file-table th { text-align: left; padding: 10px 14px; font-size: 11px; text-transform: uppercase; color: var(--text-dim); background: var(--surface2); }
.cat-table td, .file-table td { padding: 10px 14px; border-top: 1px solid var(--border); font-size: 13px; }
.cat-table .num, .file-table .num { text-align: right; font-variant-numeric: tabular-nums; }
.num.add { color: var(--add); }
.num.rem { color: var(--rem); }
.num.mod { color: var(--mod); }

.file-row { cursor: pointer; }
.file-row:hover td { background: var(--surface2); }
.path { font-family: monospace; font-size: 12px; }

.badge { display: inline-block; padding: 3px 8px; border-radius: 4px; font-size: 10px; font-weight: 700; }
.badge-added { background: rgba(78,203,141,0.2); color: var(--add); }
.badge-removed { background: rgba(232,92,92,0.2); color: var(--rem); }
.badge-modified { background: rgba(240,160,80,0.2); color: var(--mod); }

.filter-row { display: flex; gap: 8px; margin: 16px 0 8px; flex-wrap: wrap; align-items: center; }
.filter-label { font-size: 11px; color: var(--text-dim); margin-right: 8px; text-transform: uppercase; }
.filter-btn { padding: 5px 12px; border: 1px solid var(--border); border-radius: 16px; background: transparent; color: var(--text-dim); font-size: 12px; cursor: pointer; }
.filter-btn.active { background: var(--info); color: #fff; border-color: var(--info); }
.filter-btn .count { background: var(--surface2); color: var(--text-dim); padding: 1px 7px; border-radius: 10px; font-size: 10px; margin-left: 4px; }
.filter-btn.active .count { background: rgba(255,255,255,0.25); color: #fff; }

.search-row { margin: 12px 0; }
.search-row input { width: 100%; max-width: 400px; padding: 8px 14px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface); color: var(--text); font-size: 13px; outline: none; }
.search-row input:focus { border-color: var(--info); }

/* Modal viewer */
.modal-overlay { position: fixed; inset: 0; background: rgba(0,0,0,0.7); display: none; z-index: 100; }
.modal-overlay.visible { display: flex; flex-direction: column; padding: 24px; }
.modal-header { display: flex; justify-content: space-between; align-items: center; padding: 12px 20px; background: var(--surface); border-radius: 8px 8px 0 0; border-bottom: 1px solid var(--border); }
.modal-title { font-family: monospace; font-size: 13px; color: var(--text-bright); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; }
.modal-close { background: transparent; border: 1px solid var(--border); color: var(--text); padding: 6px 12px; border-radius: 4px; cursor: pointer; font-size: 12px; }
.modal-close:hover { background: var(--surface2); }

.modal-tabs { display: flex; gap: 0; padding: 0 20px; background: var(--surface); border-bottom: 1px solid var(--border); }
.modal-tab { padding: 10px 18px; background: transparent; border: none; color: var(--text-dim); cursor: pointer; font-size: 13px; border-bottom: 2px solid transparent; }
.modal-tab:hover { color: var(--text); }
.modal-tab.active { color: var(--info); border-bottom-color: var(--info); }

.modal-body { flex: 1; background: var(--surface); border-radius: 0 0 8px 8px; overflow: hidden; display: flex; flex-direction: column; }

.viewer { flex: 1; overflow: auto; }

/* Unified diff view */
.diff-view { font-family: 'Consolas', 'Monaco', monospace; font-size: 12px; line-height: 1.5; white-space: pre; padding: 12px 20px; }
.diff-line { padding: 0 8px; }
.diff-add { background: rgba(78,203,141,0.15); color: #d3f1e1; }
.diff-rem { background: rgba(232,92,92,0.15); color: #f4cccc; }
.diff-hunk { background: var(--surface2); color: var(--info); margin: 8px -20px; padding: 4px 20px; }

/* Side-by-side view */
.sbs-view { display: grid; grid-template-columns: 1fr 1fr; height: 100%; }
.sbs-pane { overflow: auto; font-family: 'Consolas', 'Monaco', monospace; font-size: 12px; line-height: 1.5; padding: 12px 16px; white-space: pre; border-right: 1px solid var(--border); }
.sbs-pane:last-child { border-right: 0; }
.sbs-pane.empty { display: flex; align-items: center; justify-content: center; color: var(--text-dim); font-family: inherit; }
.sbs-header { padding: 8px 16px; background: var(--surface2); font-size: 11px; text-transform: uppercase; color: var(--text-dim); letter-spacing: 0.5px; border-right: 1px solid var(--border); }
.sbs-headers { display: grid; grid-template-columns: 1fr 1fr; }
.sbs-headers > div:last-child { border-right: 0; }

.empty-state, .truncated-msg { padding: 40px; text-align: center; color: var(--text-dim); }
</style>
</head>
<body>

<div class="topbar">
  <div class="topbar-title">Diff Report — <span style="color:var(--info)">__CLIENT__</span> / __APP__</div>
  <div class="topbar-meta"><span>__FROM__</span> &rarr; <span>__TO__</span></div>
</div>

<div class="container">
  <div class="stat-row">
    <div class="stat-card"><div class="label">Total Changes</div><div class="value">__TOTAL__</div></div>
    <div class="stat-card"><div class="label">Added</div><div class="value add">__ADDED__</div></div>
    <div class="stat-card"><div class="label">Removed</div><div class="value rem">__REMOVED__</div></div>
    <div class="stat-card"><div class="label">Modified</div><div class="value mod">__MODIFIED__</div></div>
  </div>
  <!-- __AUDIT_NOTICE__ -->

  <h2>Summary by Category</h2>
  <table class="cat-table">
    <thead><tr><th>Category</th><th class="num">Added</th><th class="num">Removed</th><th class="num">Modified</th><th class="num">Total</th></tr></thead>
    <tbody>
      <!-- __CAT_SUMMARY_ROWS__ -->
    </tbody>
  </table>

  <h2>File Changes</h2>
  <p style="color:var(--text-dim); font-size:12px; margin-bottom:8px">Click any row to view the change.</p>

  <div class="filter-row">
    <span class="filter-label">Type:</span>
    <button class="filter-btn active" data-filter-type="change" data-value="">All</button>
    <button class="filter-btn" data-filter-type="change" data-value="added">Added</button>
    <button class="filter-btn" data-filter-type="change" data-value="removed">Removed</button>
    <button class="filter-btn" data-filter-type="change" data-value="modified">Modified</button>
  </div>

  <div class="filter-row">
    <span class="filter-label">Category:</span>
    <button class="filter-btn active" data-filter-type="category" data-value="">All</button>
    <!-- __CAT_FILTERS__ -->
  </div>

  <div class="search-row"><input type="text" id="searchInput" placeholder="Search file paths..."></div>

  <table class="file-table" id="fileTable">
    <thead><tr><th>Change</th><th>Category</th><th>Path</th></tr></thead>
    <tbody>
      <!-- __FILE_ROWS__ -->
    </tbody>
  </table>
</div>

<!-- Modal viewer -->
<div class="modal-overlay" id="modal">
  <div class="modal-header">
    <div class="modal-title" id="modalTitle"></div>
    <button class="modal-close" onclick="closeModal()">Close (Esc)</button>
  </div>
  <div class="modal-tabs" id="modalTabs">
    <button class="modal-tab active" data-tab="diff">Diff</button>
    <button class="modal-tab" data-tab="sbs">Side-by-side</button>
  </div>
  <div class="modal-body">
    <div class="viewer" id="viewer"></div>
  </div>
</div>

<script>
// __FILES_JSON__
let filters = { change: '', category: '' };
const searchInput = document.getElementById('searchInput');
const rows = Array.from(document.querySelectorAll('#fileTable tbody tr'));

function applyFilters() {
  const q = searchInput.value.toLowerCase();
  for (const row of rows) {
    const okC = !filters.change || row.dataset.change === filters.change;
    const okCat = !filters.category || row.dataset.category === filters.category;
    const okSearch = !q || row.textContent.toLowerCase().includes(q);
    row.style.display = (okC && okCat && okSearch) ? '' : 'none';
  }
}

document.querySelectorAll('.filter-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    const type = btn.dataset.filterType;
    filters[type] = btn.dataset.value;
    document.querySelectorAll(`.filter-btn[data-filter-type="${type}"]`).forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    applyFilters();
  });
});
searchInput.addEventListener('input', applyFilters);

// Modal viewer
const modal = document.getElementById('modal');
const modalTitle = document.getElementById('modalTitle');
const viewer = document.getElementById('viewer');
let activeIdx = null;
let activeTab = 'diff';

function escHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function renderDiff(unified) {
  if (!unified) return '<div class="empty-state">No textual differences (only volatile fields changed).</div>';
  const lines = unified.split('\n').map(line => {
    const cls = line.startsWith('+') && !line.startsWith('+++') ? 'diff-add'
              : line.startsWith('-') && !line.startsWith('---') ? 'diff-rem'
              : line.startsWith('@@') ? 'diff-hunk'
              : '';
    return '<div class="diff-line ' + cls + '">' + escHtml(line || ' ') + '</div>';
  });
  return '<div class="diff-view">' + lines.join('') + '</div>';
}

function renderSideBySide(file) {
  const oldHeader = file.change_type === 'added' ? '(file did not exist)' : escHtml(file.path);
  const newHeader = file.change_type === 'removed' ? '(file removed)' : escHtml(file.path);
  const oldBody = file.change_type === 'added'
    ? '<div class="sbs-pane empty">file did not exist</div>'
    : '<div class="sbs-pane">' + escHtml(file.old || '(empty)') + '</div>';
  const newBody = file.change_type === 'removed'
    ? '<div class="sbs-pane empty">file removed</div>'
    : '<div class="sbs-pane">' + escHtml(file.new || '(empty)') + '</div>';
  return '<div class="sbs-headers"><div class="sbs-header">' + oldHeader + '</div><div class="sbs-header">' + newHeader + '</div></div>'
       + '<div class="sbs-view">' + oldBody + newBody + '</div>';
}

function renderViewer() {
  const file = window.FILES[activeIdx];
  if (!file) { viewer.innerHTML = '<div class="empty-state">Not found</div>'; return; }
  if (file.truncated) {
    viewer.innerHTML = '<div class="truncated-msg">File is too large to embed in the report (>500 KB).<br>Open the source file directly to inspect.</div>';
    return;
  }
  if (activeTab === 'diff') {
    if (file.change_type === 'modified') {
      viewer.innerHTML = renderDiff(file.unified);
    } else if (file.change_type === 'added') {
      viewer.innerHTML = '<div class="diff-view">' + (file.new || '').split('\n').map(l =>
        '<div class="diff-line diff-add">+ ' + escHtml(l) + '</div>'
      ).join('') + '</div>';
    } else {
      viewer.innerHTML = '<div class="diff-view">' + (file.old || '').split('\n').map(l =>
        '<div class="diff-line diff-rem">- ' + escHtml(l) + '</div>'
      ).join('') + '</div>';
    }
  } else {
    viewer.innerHTML = renderSideBySide(file);
  }
}

function openModal(idx) {
  activeIdx = idx;
  activeTab = 'diff';
  document.querySelectorAll('.modal-tab').forEach(t => t.classList.toggle('active', t.dataset.tab === 'diff'));
  const file = window.FILES[idx];
  modalTitle.textContent = file.change_type.toUpperCase() + ': ' + file.path;
  modal.classList.add('visible');
  renderViewer();
}

function closeModal() { modal.classList.remove('visible'); activeIdx = null; }

document.querySelectorAll('.file-row').forEach(row => {
  row.addEventListener('click', () => openModal(parseInt(row.dataset.idx, 10)));
});

document.querySelectorAll('.modal-tab').forEach(tab => {
  tab.addEventListener('click', () => {
    activeTab = tab.dataset.tab;
    document.querySelectorAll('.modal-tab').forEach(t => t.classList.remove('active'));
    tab.classList.add('active');
    renderViewer();
  });
});

document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && modal.classList.contains('visible')) closeModal();
});
modal.addEventListener('click', e => {
  if (e.target === modal) closeModal();
});
</script>

</body>
</html>"""
