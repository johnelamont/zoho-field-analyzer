import json
import logging
import re
from pathlib import Path
from typing import Dict, List, Optional

from .usage import UsageTracker, UsageType, SourceType
from .rosetta import RosettaStone

logger = logging.getLogger(__name__)


def generate_viz_export(tracker: UsageTracker, rosetta: RosettaStone,
                        output_dir: Path, client_name: str = "client",
                        product: str = "crm",
                        wf_func_refs: Optional[List[dict]] = None,
                        bp_func_refs: Optional[List[dict]] = None,
                        workflows_dir: Optional[Path] = None) -> Path:
    """
    Generate a self-contained HTML flow visualization.

    Reshapes tracker + rosetta data into the structure expected by zoho-flow-viz.html,
    injects it into the template, and writes a single HTML file.

    Args:
        tracker:       Completed UsageTracker with all field profiles and usages.
        rosetta:       Completed RosettaStone with all field metadata.
        output_dir:    Directory to write the HTML file.
        client_name:   Display name shown in the viz badge.
        product:       "crm" or "recruit" — sets source_product filter for functions.
        wf_func_refs:  List of dicts from wf_analyzer.get_function_references().
        bp_func_refs:  List of dicts from bp_analyzer.get_function_references().
        workflows_dir: Path to raw workflow JSON files (for trigger type patching).
    """
    # ------------------------------------------------------------------
    # 1. FIELDS
    #    Straight from rosetta — every field in every module.
    # ------------------------------------------------------------------
    fields = []
    field_id_set = set()  # guard against duplicates

    for module_name in rosetta.get_all_modules():
        for fe in rosetta.get_module_fields(module_name):
            if not fe.api_name:
                continue
            uid = f"fld_{fe.field_id}" if fe.field_id else f"fld_{module_name}_{fe.api_name}"
            if uid in field_id_set:
                continue
            field_id_set.add(uid)
            fields.append({
                "id": uid,
                "name": fe.field_label or fe.api_name,
                "module": fe.module,
                "api_name": fe.api_name,
            })

    # ------------------------------------------------------------------
    # 2. FUNCTIONS
    #    Reconstruct from tracker usages where source_type == FUNCTION.
    #    Each unique source_id is one function.
    #    We collect: primary module, fields written, fields read.
    #    Function type is inferred from source_name prefix set during analysis.
    # ------------------------------------------------------------------
    fn_map: Dict[str, dict] = {}  # source_id -> fn record

    for profile in tracker._profiles.values():
        for usage_list in (profile.reads, profile.writes, profile.evaluations):
            for u in usage_list:
                if u.source_type != SourceType.FUNCTION:
                    continue
                if u.source_product != product and product != "all":
                    continue

                sid = u.source_id
                if sid not in fn_map:
                    # Infer trigger type from source_name prefix
                    fn_type = _infer_function_type(u.source_name)
                    fn_map[sid] = {
                        "id": f"fn_{sid}",
                        "name": u.source_name,
                        "type": fn_type,
                        "module": u.module,
                        "schedule": None,
                        "fields_written": [],
                        "fields_read": [],
                        "triggers_workflow": [],
                        "calls_webhook": None,
                        "description": "",
                        "_modules_seen": set(),
                    }

                fn = fn_map[sid]
                fn["_modules_seen"].add(u.module)

                if u.usage_type == UsageType.WRITE:
                    if u.field_api_name not in fn["fields_written"]:
                        fn["fields_written"].append(u.field_api_name)
                elif u.usage_type in (UsageType.READ, UsageType.EVALUATE):
                    if u.field_api_name not in fn["fields_read"]:
                        fn["fields_read"].append(u.field_api_name)

    # Use ref lists as ground truth for function trigger types
    wf_triggered = {r["function_name"] for r in (wf_func_refs or [])}
    bp_triggered = {r["function_name"] for r in (bp_func_refs or [])}

    # Clean up internal tracking key and refine trigger types
    functions = []
    for fn in fn_map.values():
        fn.pop("_modules_seen", None)
        # Strip prefix for matching against bare ref names
        bare_name = fn["name"]
        for prefix in ("Function: ", "Recruit Function: ", "Flow Function: "):
            if bare_name.startswith(prefix):
                bare_name = bare_name[len(prefix):]
                break
        if bare_name in bp_triggered:
            fn["type"] = "blueprint_triggered"
        elif bare_name in wf_triggered:
            fn["type"] = "workflow_triggered"
        # else keep the heuristic from _infer_function_type()
        functions.append(fn)

    functions.sort(key=lambda f: f["name"])

    # Build name->id lookup for wiring relationships.
    # Function names in viz have a prefix like "Function: " or "Flow Function: "
    # while ref lists use bare names. Build lookups for both.
    fn_by_name = {}
    for fn in functions:
        fn_by_name[fn["name"]] = fn["id"]
        # Strip known prefixes for bare-name matching
        bare = fn["name"]
        for prefix in ("Function: ", "Recruit Function: ", "Flow Function: "):
            if bare.startswith(prefix):
                bare = bare[len(prefix):]
                break
        fn_by_name[bare] = fn["id"]

    # ------------------------------------------------------------------
    # 3. WORKFLOWS
    #    Each unique source_id where source_type == WORKFLOW becomes one
    #    workflow node. We reconstruct trigger field from evaluate usages
    #    and action list from write usages.
    # ------------------------------------------------------------------
    wf_map: Dict[str, dict] = {}

    for profile in tracker._profiles.values():
        for usage_list in (profile.writes, profile.evaluations, profile.reads):
            for u in usage_list:
                if u.source_type != SourceType.WORKFLOW:
                    continue

                sid = u.source_id
                # Strip condition suffix: "Workflow: Name (cond N)" -> "Name"
                wf_name = u.source_name
                if wf_name.startswith("Workflow: "):
                    wf_name = wf_name[len("Workflow: "):]
                # Remove " (cond N)" suffix
                wf_name = re.sub(r'\s*\(cond\s+\d+\)\s*$', '', wf_name)

                if sid not in wf_map:
                    wf_map[sid] = {
                        "id": f"wf_{sid}",
                        "name": wf_name,
                        "module": u.module,
                        "trigger": {"event": "Field Edit", "field": ""},
                        "conditions": [],
                        "actions": [],
                        "called_by_function": None,
                    }

                wf = wf_map[sid]

                if u.usage_type == UsageType.EVALUATE:
                    # First evaluated field is the trigger field (heuristic)
                    if not wf["trigger"]["field"]:
                        wf["trigger"]["field"] = u.field_api_name
                    comparator = u.details.get("comparator", "")
                    value = u.details.get("value", "")
                    wf["conditions"].append({
                        "field": u.field_api_name,
                        "op": comparator,
                        "value": str(value) if not isinstance(value, str) else value,
                    })

                elif u.usage_type == UsageType.WRITE:
                    action_entry = {
                        "type": "Field Update",
                        "field": u.field_api_name,
                        "value": str(u.details.get("value", "")),
                    }
                    # Avoid exact duplicates
                    if action_entry not in wf["actions"]:
                        wf["actions"].append(action_entry)

    # Wire up called_by_function from wf_func_refs
    for ref in (wf_func_refs or []):
        fn_id = fn_by_name.get(ref.get("function_name"))
        if not fn_id:
            continue
        wf_name = ref.get("workflow", "")
        for wf in wf_map.values():
            if wf["name"] == wf_name:
                wf["called_by_function"] = fn_id
                break

    # Patch workflow trigger event from raw workflow JSON files
    if workflows_dir and workflows_dir.exists():
        event_map = {"create": "Record Create", "edit": "Field Edit", "delete": "Record Delete"}
        for wf_file in workflows_dir.glob("*.json"):
            if wf_file.name in ('workflows_index.json', 'FAILED_EXTRACTIONS.txt'):
                continue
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

    workflows = sorted(wf_map.values(), key=lambda w: w["name"])

    # ------------------------------------------------------------------
    # 4. BLUEPRINTS
    #    Each unique source_id where source_type == BLUEPRINT becomes one
    #    blueprint node.  source_name format: "BP Name > Transition Name"
    #    ENTRY usages (DURING tab) -> fields_locked
    #    WRITE usages (AFTER tab)  -> tracked on field nodes (not on bp directly)
    # ------------------------------------------------------------------
    bp_map: Dict[str, dict] = {}        # bp_name -> bp record
    bp_transitions: Dict[str, list] = {}  # bp_name -> [transition names]
    bp_entry_fields: Dict[str, set] = {}  # bp_name -> {api_names}

    for profile in tracker._profiles.values():
        for usage_list in (profile.writes, profile.entries, profile.evaluations):
            for u in usage_list:
                if u.source_type != SourceType.BLUEPRINT:
                    continue

                # source_name: "Blueprint Name > Transition Name"
                source_name = u.source_name
                if " > " in source_name:
                    bp_name, trans_name = source_name.split(" > ", 1)
                else:
                    bp_name = source_name
                    trans_name = ""

                bp_key = bp_name.strip()
                sid = u.source_id  # transition-level ID

                if bp_key not in bp_map:
                    bp_map[bp_key] = {
                        "id": f"bp_{_safe_id(bp_key)}",
                        "name": bp_key,
                        "module": u.module,
                        "transitions": [],
                        "triggers_function": None,
                        "fields_locked": [],
                    }
                    bp_transitions[bp_key] = []
                    bp_entry_fields[bp_key] = set()

                # Add transition (deduplicated by name)
                if trans_name and trans_name not in bp_transitions[bp_key]:
                    bp_transitions[bp_key].append(trans_name)
                    bp_map[bp_key]["transitions"].append({
                        "from": "",   # not available without raw blueprint JSON
                        "to": "",
                        "action": trans_name,
                    })

                # ENTRY fields -> fields_locked (user must fill during transition)
                if u.usage_type == UsageType.ENTRY:
                    bp_entry_fields[bp_key].add(u.field_api_name)

    # Finalize fields_locked
    for bp_key, bp in bp_map.items():
        bp["fields_locked"] = sorted(bp_entry_fields.get(bp_key, set()))

    # Wire up triggers_function from bp_func_refs
    for ref in (bp_func_refs or []):
        fn_id = fn_by_name.get(ref.get("function_name"))
        if not fn_id:
            continue
        # Match by blueprint name — bp_map is keyed on bp_name
        for bp_key, bp in bp_map.items():
            if bp_key in ref.get("transition", "") or ref.get("module", "") == bp["module"]:
                # More precise: check if any transition matches
                trans_name = ref.get("transition", "")
                if any(t["action"] == trans_name for t in bp["transitions"]):
                    if bp["triggers_function"] is None:
                        bp["triggers_function"] = fn_id
                    elif isinstance(bp["triggers_function"], list):
                        if fn_id not in bp["triggers_function"]:
                            bp["triggers_function"].append(fn_id)
                    elif bp["triggers_function"] != fn_id:
                        bp["triggers_function"] = [bp["triggers_function"], fn_id]
                    break

    blueprints = sorted(bp_map.values(), key=lambda b: b["name"])

    # ------------------------------------------------------------------
    # 5. ASSEMBLE & INJECT INTO HTML TEMPLATE
    # ------------------------------------------------------------------
    viz_data = {
        "client": client_name,
        "product": product,
        "functions": functions,
        "fields": fields,
        "blueprints": blueprints,
        "workflows": workflows,
        "webhooks": [],
        "org_variables": [],
    }

    # Find the HTML template (same directory as this module)
    here = Path(__file__).parent
    template_path = here / "zoho-flow-viz.html"
    if not template_path.exists():
        raise FileNotFoundError(
            f"zoho-flow-viz.html not found at {template_path}"
        )

    template = template_path.read_text(encoding="utf-8")

    # Inject data as JS variable assignment
    data_js = f"var D = {json.dumps(viz_data, separators=(',', ':'))};"
    html = template.replace("// __VIZ_DATA_INJECT__", data_js)

    # Inject client name into the header badge
    html = html.replace(">demo-client<", f">{client_name.upper()}<")

    # Write self-contained HTML
    safe_name = client_name.lower().replace(" ", "_")
    filepath = output_dir / f"{safe_name}_flow_viz.html"
    output_dir.mkdir(parents=True, exist_ok=True)
    filepath.write_text(html, encoding="utf-8")

    logger.info(
        f"Viz export: {filepath} — "
        f"{len(functions)} functions, {len(fields)} fields, "
        f"{len(blueprints)} blueprints, {len(workflows)} workflows"
    )
    return filepath


# ------------------------------------------------------------------
# Helpers (module-private)
# ------------------------------------------------------------------

def _infer_function_type(source_name: str) -> str:
    """
    Infer Deluge function trigger type from the source_prefix set during analysis.

    source_prefix values (set in main.py / deluge_analyzer):
      "Function"          -> CRM function  (type inferred from name heuristics)
      "Recruit Function"  -> recruit function
      "Flow Function"     -> flow / scheduled

    Heuristic type mapping (best-effort without raw function metadata):
      - "Flow Function *"   -> "scheduled"
      - "Recruit Function *"-> "standalone"
      - contains "Blueprint"-> "blueprint_triggered"
      - contains "Workflow" -> "workflow_triggered"
      - default             -> "standalone"
    """
    name_lower = source_name.lower()
    if source_name.startswith("Flow Function"):
        return "scheduled"
    if "blueprint" in name_lower:
        return "blueprint_triggered"
    if "workflow" in name_lower:
        return "workflow_triggered"
    if "scheduled" in name_lower or "nightly" in name_lower or "daily" in name_lower:
        return "scheduled"
    return "standalone"


def _safe_id(name: str) -> str:
    """Convert a name to a safe ID string."""
    return re.sub(r'[^a-zA-Z0-9_]', '_', name)[:40]
