"""
Creator HTML Report Builder

Generates a self-contained HTML field analysis report for a Creator application,
similar to the CRM field analysis report.
"""
import json
import logging
from pathlib import Path

from .creator_ds_parser import CreatorApp

logger = logging.getLogger(__name__)


def build_creator_html(app: CreatorApp, output_path: Path) -> Path:
    """Build a self-contained HTML report for a Creator app."""
    payload = _build_payload(app)
    payload_json = json.dumps(payload, separators=(',', ':'))

    html = CREATOR_HTML_TEMPLATE.replace('// __DATA_INJECT__', f'DATA = {payload_json};')
    html = html.replace('__APP_NAME__', _esc(app.name))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding='utf-8')

    size_kb = output_path.stat().st_size / 1024
    logger.info(f"Creator HTML report: {output_path} ({size_kb:.0f} KB)")
    return output_path


def _build_payload(app: CreatorApp) -> dict:
    """Convert CreatorApp into JSON payload for the HTML viewer."""
    forms = {}
    total_fields = 0
    total_referenced = 0
    total_unreferenced = 0

    for form_name, form in app.forms.items():
        fields = {}
        for fname, fld in form.fields.items():
            is_used = bool(fld.read_by or fld.written_by or fld.evaluated_by)
            if is_used:
                total_referenced += 1
            else:
                total_unreferenced += 1
            total_fields += 1

            # Build usage summary
            parts = []
            if fld.read_by:
                parts.append(f"R:{len(fld.read_by)}")
            if fld.written_by:
                parts.append(f"W:{len(fld.written_by)}")
            if fld.evaluated_by:
                parts.append(f"Ev:{len(fld.evaluated_by)}")
            usage_summary = " ".join(parts) if parts else "unreferenced"

            fields[fname] = {
                "label": fld.display_name,
                "api_name": fld.api_name,
                "data_type": fld.field_type,
                "required": fld.required,
                "unique": fld.unique,
                "visible": fld.visibility,
                "values": fld.values[:20] if fld.values else [],
                "formula": fld.formula,
                "is_used": is_used,
                "usage_summary": usage_summary,
                "status": "referenced" if is_used else ("disabled" if not fld.visibility else "unreferenced"),
                "reads": fld.read_by,
                "writes": fld.written_by,
                "evaluations": fld.evaluated_by,
            }

        forms[form_name] = {
            "display_name": form.display_name,
            "field_count": len(form.fields),
            "fields": fields,
        }

    reports = []
    for r in app.reports:
        reports.append({
            "api_name": r.api_name,
            "display_name": r.display_name,
            "type": r.report_type,
            "source_form": r.source_form,
            "columns": r.columns,
            "filter": r.filter_criteria,
            "is_default": r.is_default,
        })

    workflows = []
    for wf in app.workflows:
        workflows.append({
            "api_name": wf.api_name,
            "display_name": wf.display_name,
            "type": wf.workflow_type,
            "target_form": wf.target_form,
            "event": wf.event,
        })

    functions = []
    for fn in app.functions:
        functions.append({
            "name": fn.name,
            "return_type": fn.return_type,
            "parameters": fn.parameters,
        })

    return {
        "app_name": app.name,
        "summary": {
            "total_forms": len(app.forms),
            "total_fields": total_fields,
            "referenced": total_referenced,
            "unreferenced": total_unreferenced,
            "total_reports": len(app.reports),
            "total_workflows": len(app.workflows),
            "total_functions": len(app.functions),
        },
        "forms": forms,
        "reports": reports,
        "workflows": workflows,
        "functions": functions,
    }


def _esc(s: str) -> str:
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


CREATOR_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Creator Field Analysis - __APP_NAME__</title>
<style>
:root {
  --bg: #1a1b26; --surface: #24283b; --surface2: #292e42;
  --text: #c0caf5; --text-dim: #565f89; --text-bright: #e0e0e0;
  --accent-blue: #5b8af5; --accent-green: #4ecb8d; --accent-orange: #f0a050;
  --accent-red: #e85c5c; --accent-purple: #a78bfa;
  --border: #3b4261;
}
* { margin:0; padding:0; box-sizing:border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: var(--bg); color: var(--text); }

.topbar { background: var(--surface); border-bottom: 1px solid var(--border); padding: 12px 24px; display: flex; align-items: center; justify-content: space-between; position: sticky; top: 0; z-index: 100; }
.topbar-left { display: flex; align-items: center; gap: 12px; }
.topbar-title { font-size: 16px; font-weight: 600; }
.topbar-badge { background: var(--accent-purple); color: #fff; padding: 2px 10px; border-radius: 4px; font-size: 11px; font-weight: 700; }
.topbar-stats { display: flex; gap: 16px; font-size: 13px; color: var(--text-dim); }
.topbar-stats span { color: var(--text-bright); font-weight: 600; }

.layout { display: flex; height: calc(100vh - 49px); }
.sidebar { width: 260px; background: var(--surface); border-right: 1px solid var(--border); overflow-y: auto; padding: 12px 0; flex-shrink: 0; }
.sidebar-title { padding: 8px 16px; font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-dim); letter-spacing: 1px; }
.sidebar-item { padding: 8px 16px; cursor: pointer; font-size: 13px; display: flex; justify-content: space-between; align-items: center; border-left: 3px solid transparent; }
.sidebar-item:hover { background: var(--surface2); }
.sidebar-item.active { background: var(--surface2); border-left-color: var(--accent-blue); color: var(--accent-blue); }
.sidebar-count { font-size: 11px; color: var(--text-dim); }

.main { flex: 1; overflow-y: auto; padding: 24px; }

.search-box { padding: 8px 16px; }
.search-box input { width: 100%; padding: 8px 12px; border: 1px solid var(--border); border-radius: 6px; background: var(--bg); color: var(--text); font-size: 13px; outline: none; }
.search-box input:focus { border-color: var(--accent-blue); }

.stat-row { display: flex; gap: 12px; margin-bottom: 20px; flex-wrap: wrap; }
.stat-card { background: var(--surface); border-radius: 8px; padding: 16px 20px; min-width: 120px; }
.stat-card .label { font-size: 11px; text-transform: uppercase; color: var(--text-dim); margin-bottom: 4px; }
.stat-card .value { font-size: 24px; font-weight: 700; }
.stat-card .value.blue { color: var(--accent-blue); }
.stat-card .value.green { color: var(--accent-green); }
.stat-card .value.orange { color: var(--accent-orange); }
.stat-card .value.red { color: var(--accent-red); }
.stat-card .value.purple { color: var(--accent-purple); }

.filter-row { display: flex; gap: 8px; margin-bottom: 16px; flex-wrap: wrap; }
.filter-btn { padding: 5px 14px; border: 1px solid var(--border); border-radius: 16px; background: transparent; color: var(--text-dim); font-size: 12px; cursor: pointer; }
.filter-btn.active { background: var(--accent-blue); color: #fff; border-color: var(--accent-blue); }

.field-table { width: 100%; border-collapse: collapse; }
.field-table th { text-align: left; padding: 10px 12px; font-size: 11px; text-transform: uppercase; color: var(--text-dim); border-bottom: 1px solid var(--border); cursor: pointer; }
.field-table td { padding: 10px 12px; border-bottom: 1px solid var(--border); font-size: 13px; }
.field-table tr:hover { background: var(--surface2); cursor: pointer; }

.field-name { font-weight: 600; }
.field-api { font-size: 11px; color: var(--text-dim); }
.type-badge { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 11px; background: var(--surface2); color: var(--text-dim); }
.required-badge { color: var(--accent-orange); font-size: 11px; margin-left: 4px; }
.usage-badge { display: inline-block; padding: 2px 6px; border-radius: 3px; font-size: 11px; margin: 1px; }
.usage-badge.ref { background: rgba(78,203,141,0.15); color: var(--accent-green); }
.usage-badge.unref { background: rgba(240,160,80,0.15); color: var(--accent-orange); }
.usage-badge.disabled { background: rgba(232,92,92,0.15); color: var(--accent-red); }

.detail-panel { background: var(--surface); border-radius: 8px; padding: 24px; margin-top: 16px; display: none; }
.detail-panel.visible { display: block; }
.detail-title { font-size: 20px; font-weight: 700; margin-bottom: 4px; }
.detail-api { color: var(--accent-green); font-size: 13px; margin-bottom: 16px; }
.detail-meta { display: flex; gap: 16px; flex-wrap: wrap; margin-bottom: 20px; }
.detail-meta-item { background: var(--surface2); padding: 10px 16px; border-radius: 6px; }
.detail-meta-item .label { font-size: 10px; text-transform: uppercase; color: var(--text-dim); }
.detail-meta-item .value { font-size: 14px; font-weight: 600; margin-top: 2px; }

.usage-section { margin-top: 16px; }
.usage-section h3 { font-size: 14px; margin-bottom: 8px; display: flex; align-items: center; gap: 8px; }
.usage-section h3 .count { background: var(--accent-blue); color: #fff; padding: 1px 8px; border-radius: 10px; font-size: 11px; }
.usage-list { list-style: none; }
.usage-list li { padding: 10px 14px; margin-bottom: 4px; background: var(--surface2); border-radius: 6px; border-left: 3px solid var(--accent-blue); }
.usage-source { font-weight: 600; font-size: 13px; }
.usage-context { font-size: 12px; color: var(--text-dim); margin-top: 4px; font-family: monospace; }

.breadcrumb { font-size: 12px; color: var(--text-dim); margin-bottom: 8px; }
.breadcrumb a { color: var(--accent-blue); text-decoration: none; cursor: pointer; }
</style>
</head>
<body>

<div class="topbar">
  <div class="topbar-left">
    <div class="topbar-title">Creator Field Analysis</div>
    <div class="topbar-badge">__APP_NAME__</div>
  </div>
  <div class="topbar-stats" id="topStats"></div>
</div>

<div class="layout">
  <div class="sidebar">
    <div class="search-box"><input type="text" id="searchInput" placeholder="Search fields..."></div>
    <div class="sidebar-title">Forms</div>
    <div id="formList"></div>
  </div>
  <div class="main" id="mainContent"></div>
</div>

<script>
// __DATA_INJECT__

let currentForm = null;
let currentField = null;
let currentFilter = 'all';

function init() {
  const s = DATA.summary;
  document.getElementById('topStats').innerHTML =
    '<span>' + s.total_fields + '</span> fields ' +
    '<span style="color:var(--accent-green)">' + s.referenced + '</span> referenced ' +
    '<span style="color:var(--accent-orange)">' + s.unreferenced + '</span> unreferenced';

  renderFormList();
  const firstForm = Object.keys(DATA.forms)[0];
  if (firstForm) selectForm(firstForm);

  document.getElementById('searchInput').addEventListener('input', function() {
    if (currentForm) renderFormFields(currentForm);
  });
}

function renderFormList() {
  const el = document.getElementById('formList');
  let html = '';
  const forms = Object.entries(DATA.forms).sort((a,b) => {
    const aRef = Object.values(a[1].fields).filter(f => f.is_used).length;
    const bRef = Object.values(b[1].fields).filter(f => f.is_used).length;
    return bRef - aRef;
  });

  for (const [name, form] of forms) {
    const refCount = Object.values(form.fields).filter(f => f.is_used).length;
    const total = Object.keys(form.fields).length;
    html += '<div class="sidebar-item' + (name === currentForm ? ' active' : '') + '" onclick="selectForm(\'' + esc(name) + '\')">' +
      '<span>' + esc(form.display_name) + '</span>' +
      '<span class="sidebar-count">' + refCount + '/' + total + '</span></div>';
  }
  el.innerHTML = html;
}

function selectForm(formName) {
  currentForm = formName;
  currentField = null;
  currentFilter = 'all';
  renderFormList();
  renderFormFields(formName);
}

function renderFormFields(formName) {
  const form = DATA.forms[formName];
  if (!form) return;

  const search = document.getElementById('searchInput').value.toLowerCase();
  const fields = Object.values(form.fields);

  const referenced = fields.filter(f => f.is_used).length;
  const unreferenced = fields.filter(f => !f.is_used && f.visible).length;
  const disabled = fields.filter(f => !f.visible).length;
  const hasReads = fields.filter(f => f.reads.length > 0).length;
  const hasWrites = fields.filter(f => f.writes.length > 0).length;
  const hasEvals = fields.filter(f => f.evaluations.length > 0).length;

  let html = '<div class="breadcrumb"><a onclick="selectForm(\'' + esc(formName) + '\')">All Forms</a> &rsaquo; ' + esc(form.display_name) + '</div>';
  html += '<h2 style="margin-bottom:16px">' + esc(form.display_name) + '</h2>';

  html += '<div class="stat-row">';
  html += '<div class="stat-card"><div class="label">Total Fields</div><div class="value blue">' + fields.length + '</div></div>';
  html += '<div class="stat-card"><div class="label">Referenced</div><div class="value green">' + referenced + '</div></div>';
  html += '<div class="stat-card"><div class="label">Unreferenced</div><div class="value orange">' + unreferenced + '</div></div>';
  html += '<div class="stat-card"><div class="label">Reads</div><div class="value">' + hasReads + '</div></div>';
  html += '<div class="stat-card"><div class="label">Writes</div><div class="value">' + hasWrites + '</div></div>';
  html += '<div class="stat-card"><div class="label">Evaluations</div><div class="value">' + hasEvals + '</div></div>';
  html += '</div>';

  html += '<div class="filter-row">';
  const filters = [
    ['all', 'All ' + fields.length],
    ['referenced', 'Referenced ' + referenced],
    ['unreferenced', 'Unreferenced ' + unreferenced],
    ['required', 'Required ' + fields.filter(f => f.required).length],
  ];
  for (const [key, label] of filters) {
    html += '<button class="filter-btn' + (currentFilter === key ? ' active' : '') + '" onclick="setFilter(\'' + key + '\')">' + label + '</button>';
  }
  html += '</div>';

  html += '<table class="field-table"><thead><tr><th>Field</th><th>Type</th><th>Usage</th></tr></thead><tbody>';

  let filtered = fields;
  if (currentFilter === 'referenced') filtered = fields.filter(f => f.is_used);
  else if (currentFilter === 'unreferenced') filtered = fields.filter(f => !f.is_used && f.visible);
  else if (currentFilter === 'required') filtered = fields.filter(f => f.required);

  if (search) {
    filtered = filtered.filter(f =>
      f.label.toLowerCase().includes(search) ||
      f.api_name.toLowerCase().includes(search)
    );
  }

  filtered.sort((a, b) => a.label.localeCompare(b.label));

  for (const f of filtered) {
    const statusClass = f.is_used ? 'ref' : (f.visible ? 'unref' : 'disabled');
    const statusLabel = f.is_used ? f.usage_summary : (f.visible ? 'unreferenced' : 'disabled');
    const reqBadge = f.required ? '<span class="required-badge">*</span>' : '';

    html += '<tr onclick="showField(\'' + esc(formName) + '\',\'' + esc(f.api_name) + '\')">';
    html += '<td><div class="field-name">' + esc(f.label) + reqBadge + '</div><div class="field-api">' + esc(f.api_name) + '</div></td>';
    html += '<td><span class="type-badge">' + esc(f.data_type) + '</span></td>';
    html += '<td><span class="usage-badge ' + statusClass + '">' + statusLabel + '</span></td>';
    html += '</tr>';
  }

  html += '</tbody></table>';
  html += '<div class="detail-panel" id="detailPanel"></div>';

  document.getElementById('mainContent').innerHTML = html;
}

function setFilter(f) { currentFilter = f; renderFormFields(currentForm); }

function showField(formName, fieldName) {
  const form = DATA.forms[formName];
  const f = form.fields[fieldName];
  if (!f) return;

  let html = '<div class="breadcrumb"><a onclick="selectForm(\'' + esc(formName) + '\')">All Forms</a> &rsaquo; <a onclick="selectForm(\'' + esc(formName) + '\')">' + esc(form.display_name) + '</a> &rsaquo; ' + esc(f.label) + '</div>';
  html += '<div class="detail-title">' + esc(f.label) + '</div>';
  html += '<div class="detail-api">' + esc(f.api_name) + '</div>';

  html += '<div class="detail-meta">';
  html += '<div class="detail-meta-item"><div class="label">Form</div><div class="value">' + esc(form.display_name) + '</div></div>';
  html += '<div class="detail-meta-item"><div class="label">Type</div><div class="value">' + esc(f.data_type) + '</div></div>';
  html += '<div class="detail-meta-item"><div class="label">Required</div><div class="value">' + (f.required ? 'Yes' : 'No') + '</div></div>';
  html += '<div class="detail-meta-item"><div class="label">Usage</div><div class="value">' + (f.is_used ? f.usage_summary : 'Unreferenced') + '</div></div>';
  html += '</div>';

  if (f.values && f.values.length > 0) {
    html += '<div style="margin-bottom:16px"><strong style="font-size:12px;color:var(--text-dim)">PICKLIST VALUES:</strong> <span style="font-size:12px">' + f.values.map(v => esc(v)).join(', ') + '</span></div>';
  }

  if (f.writes.length > 0) {
    html += '<div class="usage-section"><h3>Written By <span class="count">' + f.writes.length + '</span></h3><ul class="usage-list">';
    for (const u of f.writes) {
      html += '<li style="border-left-color:var(--accent-red)"><div class="usage-source">' + esc(u.source) + '</div>';
      if (u.context) html += '<div class="usage-context">' + esc(u.context) + '</div>';
      html += '</li>';
    }
    html += '</ul></div>';
  }

  if (f.reads.length > 0) {
    html += '<div class="usage-section"><h3>Read By <span class="count">' + f.reads.length + '</span></h3><ul class="usage-list">';
    for (const u of f.reads) {
      html += '<li style="border-left-color:var(--accent-green)"><div class="usage-source">' + esc(u.source) + '</div>';
      if (u.context) html += '<div class="usage-context">' + esc(u.context) + '</div>';
      html += '</li>';
    }
    html += '</ul></div>';
  }

  if (f.evaluations.length > 0) {
    html += '<div class="usage-section"><h3>Evaluated By <span class="count">' + f.evaluations.length + '</span></h3><ul class="usage-list">';
    for (const u of f.evaluations) {
      html += '<li style="border-left-color:var(--accent-orange)"><div class="usage-source">' + esc(u.source) + '</div>';
      if (u.context) html += '<div class="usage-context">' + esc(u.context) + '</div>';
      html += '</li>';
    }
    html += '</ul></div>';
  }

  if (!f.is_used) {
    html += '<div style="padding:30px;text-align:center;color:var(--text-dim)">This field is not referenced by any workflow, function, or report.</div>';
  }

  const panel = document.getElementById('detailPanel');
  panel.innerHTML = html;
  panel.className = 'detail-panel visible';
  panel.scrollIntoView({ behavior: 'smooth' });
}

function esc(s) { if (!s) return ''; return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }

init();
</script>
</body>
</html>"""
