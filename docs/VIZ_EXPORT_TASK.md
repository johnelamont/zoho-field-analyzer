# Task: Integrate Flow Visualizer into Analyzer Pipeline

## Goal

The analyzer pipeline currently generates `viz_data.json` (structured data for a
force-directed flow visualization). The goal is to change this so the pipeline
produces a **fully self-contained HTML file** instead — with the JSON data baked
in — so clients can open it with a double-click, no local server required.

This is the same pattern already used by `build_html_report()` in `html_builder.py`,
which injects data into a template via string replacement.

---

## Background

Two prior work products exist:

1. **`zoho-flow-viz.html`** — a D3.js force-directed visualization. This is the
   HTML template. It currently has a `loadData()` function that tries to `fetch()`
   `viz_data.json` and falls back to hardcoded `DEMO_DATA`. For the self-contained
   output, we want to **skip the fetch entirely** and inject real data at build time,
   exactly like `build_html_report()` does.

2. **`generate_viz_export()`** — a function written for `output.py` that builds the
   viz data structure from `tracker` and `rosetta` and writes `viz_data.json`.
   This needs to be **changed** to produce HTML instead of JSON, and **extended**
   to wire up several relationships that are currently collected but never used
   (see Missing Relationships section below).

---

## What Needs To Change

### 1. `zoho-flow-viz.html` → becomes a template

Modify the HTML file so the `DEMO_DATA` block and the `loadData()` function are
replaced with a simple injection point, similar to how `viewer_template.html` works.

Specifically, replace the `loadData()` function and the `window.addEventListener`
bootstrap with something like:

```javascript
// __VIZ_DATA_INJECT__
// (replaced at build time by generate_viz_export())

window.addEventListener('DOMContentLoaded', ()=>{
  initSVG(); initSidebar(); render('all');
  setTimeout(()=>document.getElementById('detailPanel').classList.remove('hidden'),600);
});
```

The `DEMO_DATA` const and `let D = null` can stay for local development use —
just make `loadData()` synchronous and assign `D = DEMO_DATA` when no injected
data is present. Or remove `loadData()` entirely. Your call on the cleanest approach.

### 2. `output.py` — change `generate_viz_export()`

**Change the signature** to accept function reference lists and workflows_dir:

```python
def generate_viz_export(tracker, rosetta, output_dir, client_name="client",
                        product="crm", wf_func_refs=None, bp_func_refs=None,
                        workflows_dir=None):
```

Where:
- `wf_func_refs` — list of dicts from `wf_analyzer.get_function_references()`
- `bp_func_refs` — list of dicts from `bp_analyzer.get_function_references()`
- `workflows_dir` — Path to raw workflow JSON files (for trigger type patching)

Each ref list contains dicts with keys: `function_name`, `function_id`,
`workflow`/`transition`, `module`.

**Change the output** from JSON to self-contained HTML:

- Read `zoho-flow-viz.html` as a template (find it relative to `output.py`,
  same as `generate_html_viewer()` finds `viewer_template.html`)
- Build the viz data dict (same logic as now, plus wiring fixes below)
- Inject via string replacement:
  ```python
  data_js = f"const D = {json.dumps(viz_data, separators=(',', ':'))};"
  html = template.replace('// __VIZ_DATA_INJECT__', data_js)
  ```
- Replace client name placeholder: `html = html.replace('>BLADES<', f'>{client_name.upper()}<')`
- Write to `output_dir / f"{client_name.lower()}_flow_viz.html"`
- Return the path

### 3. `main.py` — update both call sites

**In `run_analysis()` Phase 6**, change the viz export call to:
```python
viz_path = output.generate_viz_export(
    tracker, rosetta, output_dir,
    client_name=client_name,
    product="crm",
    wf_func_refs=wf_analyzer.get_function_references(workflows_dir),
    bp_func_refs=bp_func_refs,   # already computed in Phase 3, line ~237
    workflows_dir=workflows_dir,
)
```

Note: `bp_func_refs` is already computed in Phase 3
(`bp_func_refs = bp_analyzer.get_function_references(blueprints_dir)`) but is
never used downstream — this task wires it up for the first time.

**In `run_recruit_analysis()` Phase 6**, same pattern using the recruit analyzer
instances.

---

## Missing Relationships to Wire Up

These are all cases where data is collected by the analyzers but never flows
through to the viz output. Fix all of these inside `generate_viz_export()`.

### A. Workflow → Function (called_by_function)

`wf_func_refs` contains `{function_name, workflow, module}` for every workflow
that calls a function as an instant or scheduled action.

For each ref, find the matching workflow node by name and set:
```python
wf["called_by_function"] = fn_id  # matched by function_name
```

Build a name→id lookup before the loop:
```python
fn_by_name = {fn["name"]: fn["id"] for fn in functions}
```
Then resolve `wf_func_refs[i]["function_name"]` against it.

### B. Blueprint → Function (triggers_function)

Same pattern using `bp_func_refs`. Each ref has `{function_name, transition, module}`.

Match to the blueprint by comparing the blueprint name (the blueprint node was
keyed on `bp_name`, extracted from the `"BP Name > Transition"` source_name
format). Set:
```python
bp["triggers_function"] = fn_id
```

A blueprint may call more than one function across its transitions — store as
a list if multiple, or the first match if keeping it simple for now.

### C. Function trigger type (type field)

Currently `_infer_function_type()` guesses from the function name string alone.
Now that we have `wf_func_refs` and `bp_func_refs`, use them as ground truth:

```python
wf_triggered = {r["function_name"] for r in (wf_func_refs or [])}
bp_triggered = {r["function_name"] for r in (bp_func_refs or [])}

# When building each function node:
if fn["name"] in bp_triggered:
    fn["type"] = "blueprint_triggered"
elif fn["name"] in wf_triggered:
    fn["type"] = "workflow_triggered"
else:
    fn["type"] = _infer_function_type(fn["name"])  # fallback for scheduled/standalone
```

### D. Workflow trigger type (trigger.event)

Currently hardcoded to `"Field Edit"` for all workflows. The raw workflow JSON
files contain `execute_when.type` which is `"create"`, `"edit"`, or `"delete"`.

After building `wf_map` from the tracker, do a second pass over the raw workflow
JSON files to patch in the correct trigger event:

```python
if workflows_dir and workflows_dir.exists():
    event_map = {"create": "Record Create", "edit": "Field Edit", "delete": "Record Delete"}
    for wf_file in workflows_dir.glob("*.json"):
        try:
            raw = json.loads(wf_file.read_text(encoding='utf-8'))
            wf_name = raw.get('name', '')
            trigger_type = raw.get('execute_when', {}).get('type', '')
            event_label = event_map.get(trigger_type, trigger_type.title())
            for wf in wf_map.values():
                if wf["name"] == wf_name:
                    wf["trigger"]["event"] = event_label
                    break
        except Exception:
            pass
```

### E. Workflow trigger field (trigger.field)

Currently the viz uses the first evaluated criteria field as a heuristic for the
trigger field. This is the best available approximation — the actual trigger field
is not always present in `execute_when.details`. Leave the heuristic as-is but
the event label fix in item D above ensures the trigger *type* is at least correct.

---

## File Locations

```
src/analyzers/
  main.py               ← two call sites for generate_viz_export(), need updating
  output.py             ← generate_viz_export() lives here, needs updating
  zoho-flow-viz.html    ← template, lives next to output.py (same as viewer_template.html)
```

---

## Notes / Gotchas

- The existing `generate_html_viewer()` function in `output.py` is a good reference
  for the template-load + inject + write pattern. Follow that exactly.
- `rosetta` is passed as the second argument — `from .rosetta import RosettaStone`
  may need to be added to `output.py` imports if not already present.
- The viz data can be large. Use `json.dumps(..., separators=(',', ':'))` (no spaces).
- `bp_func_refs` is already computed in `run_analysis()` Phase 3 (line ~237) but
  never used downstream — this task wires it up for the first time.
- `webhooks` and `org_variables` will remain empty lists — handled in a separate task.
- A self-loop rendering bug was observed in the viz (a node connecting back to itself).
  This is likely caused by a field `api_name` colliding with a function `source_id`
  during link resolution in `buildGraph()` in the HTML. Prefixed IDs (`fn_`, `fld_`,
  `bp_`, `wf_`) in the viz data should prevent this — verify that `buildGraph()`
  always resolves links by prefixed ID and never by bare name.
