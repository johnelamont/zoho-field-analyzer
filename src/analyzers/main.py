"""
Zoho Field Analyzer - Main Pipeline

Orchestrates the full analysis:
  CRM Pipeline:
    1. Build Rosetta Stone from CRM modules data
    2. Register all CRM fields in usage tracker
    3. Run blueprint analyzer (CRM)
    4. Run workflow analyzer (CRM)
    5. Run Deluge function analyzer (CRM + Flow)
    6. Generate outputs (human + AI readable)
    7. Build self-contained HTML report

  Recruit Pipeline (auto-discovered, runs independently):
    1. Build Rosetta Stone from recruit modules
    2. Register recruit fields in usage tracker
    3. Run recruit blueprint analyzer
    4. Run recruit workflow analyzer
    5. Run recruit Deluge function analyzer
    6. Generate outputs + HTML report

Auto-discovery:
  New layout: raw_dir = data/blades/raw/crm/
    data/blades/raw/flow/functions/      (analyzed with CRM)
    data/blades/raw/recruit/             (separate pipeline)

  Legacy layout: raw_dir = data/blades/raw/
    data/blades-flow/raw/flow_functions/ (analyzed with CRM)
    data/blades-recruit/raw/             (separate pipeline)

Output:
  New:    data/blades/output/blades_field_analysis.html
  Legacy: output/blades/blades_field_analysis.html

Use analyze.py for the preferred CLI entry point.
"""
import json
import logging
import sys
from pathlib import Path
from datetime import datetime

from .rosetta import RosettaStone
from .usage import UsageTracker
from .blueprint_analyzer import BlueprintAnalyzer
from .workflow_analyzer import WorkflowAnalyzer
from .deluge_analyzer import DelugeAnalyzer
from .widget_analyzer import WidgetAnalyzer
from .creator_analyzer import CreatorAnalyzer
from .recruit.blueprint_analyzer import RecruitBlueprintAnalyzer
from .recruit.workflow_analyzer import RecruitWorkflowAnalyzer
from . import output
from .generate_viz_export import generate_viz_export
from .html_builder import build_html_report

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


# =====================================================
# Product source registry (for CRM Deluge function discovery)
# =====================================================
# Products with their own separate pipeline (e.g., Recruit) should
# NOT be listed here — they get their own analysis run.
#
PRODUCT_SOURCES = {
    'flow': {
        'app': 'flow',
        'subdir': 'functions',
        'prefix': 'Flow Function',
        # Legacy layout (pre-restructure)
        'legacy_suffix': 'flow',
        'legacy_subdir': 'flow_functions',
    },
}


def _resolve_subdir(base: Path, new_name: str, legacy_name: str = None) -> Path:
    """Return the first existing subdirectory, preferring new layout."""
    new = base / new_name
    if new.exists():
        return new
    if legacy_name:
        legacy = base / legacy_name
        if legacy.exists():
            return legacy
    return new  # Return new path even if missing (caller checks existence)


def discover_product_dirs(raw_dir: Path) -> list:
    """
    Auto-discover sibling product extraction directories for CRM Deluge analysis.

    New layout: raw_dir = data/blades/raw/crm/
      Looks for: data/blades/raw/flow/functions/

    Legacy layout: raw_dir = data/blades/raw/
      Looks for: data/blades-flow/raw/flow_functions/

    Returns list of (product_name, functions_dir, source_prefix) tuples.
    """
    found = []
    for product, cfg in PRODUCT_SOURCES.items():
        # New layout: sibling app dir under same raw/
        new_path = raw_dir.parent / cfg['app'] / cfg['subdir']
        if new_path.exists() and any(new_path.glob("*.txt")):
            found.append((product, new_path, cfg['prefix']))
            logger.info(f"  Auto-discovered {product}: {new_path}")
            continue

        # Legacy layout: sibling client dir
        if raw_dir.name == 'raw':
            client_dir = raw_dir.parent
        else:
            client_dir = raw_dir.parent.parent  # raw_dir is data/client/raw/crm
        data_root = client_dir.parent
        base_client = client_dir.name
        legacy = data_root / f"{base_client}-{cfg['legacy_suffix']}" / 'raw' / cfg['legacy_subdir']
        if legacy.exists() and any(legacy.glob("*.txt")):
            found.append((product, legacy, cfg['prefix']))
            logger.info(f"  Auto-discovered {product} (legacy): {legacy}")
        else:
            logger.debug(f"  No {product} data found")

    return found


def _find_recruit_raw(raw_dir: Path) -> Path | None:
    """
    Find the recruit raw data directory.

    New layout: raw_dir = data/blades/raw/crm/
      Looks for: data/blades/raw/recruit/

    Legacy layout: raw_dir = data/blades/raw/
      Looks for: data/blades-recruit/raw/

    Returns the path if found, otherwise None.
    """
    # New layout: sibling app dir under same raw/
    recruit_new = raw_dir.parent / 'recruit'
    new_subdirs = ['modules', 'blueprints', 'workflows', 'functions']
    if recruit_new.exists() and any((recruit_new / sd).exists() for sd in new_subdirs):
        return recruit_new

    # Legacy layout: sibling client dir
    if raw_dir.name == 'raw':
        client_dir = raw_dir.parent
    else:
        client_dir = raw_dir.parent.parent
    data_root = client_dir.parent
    base_client = client_dir.name

    recruit_legacy = data_root / f"{base_client}-recruit" / 'raw'
    if recruit_legacy.exists():
        legacy_subdirs = ['recruit_modules', 'recruit_blueprints', 'recruit_workflows', 'recruit_functions']
        if any((recruit_legacy / sd).exists() for sd in legacy_subdirs):
            return recruit_legacy

    return None


def run_analysis(raw_dir: Path, output_dir: Path, client_name: str = "Client"):
    """
    Run the CRM field analysis pipeline, then auto-discover and run Recruit if present.

    Args:
        raw_dir: Path to raw CRM extraction data (e.g., data/blades/raw)
        output_dir: Path to write CRM analysis results
        client_name: Display name for the client (shown in HTML report badge)
    """
    start_time = datetime.now()
    logger.info(f"Starting CRM field analysis on {raw_dir}")

    modules_dir = raw_dir / 'modules'
    blueprints_dir = raw_dir / 'blueprints'
    workflows_dir = raw_dir / 'workflows'
    functions_dir = raw_dir / 'functions'

    # Validate required CRM directories exist
    for d, name in [(modules_dir, 'modules'), (blueprints_dir, 'blueprints'),
                     (workflows_dir, 'workflows'), (functions_dir, 'functions')]:
        if not d.exists():
            logger.error(f"Missing directory: {d}")
            logger.error(f"Expected raw extraction data in {raw_dir}")
            return

    # Auto-discover sibling product extractions (Flow, etc. — NOT Recruit)
    logger.info("Discovering product data sources...")
    product_dirs = discover_product_dirs(raw_dir)

    # Create output directory
    output_dir.mkdir(parents=True, exist_ok=True)

    # =====================================================
    # Phase 1: Build the Rosetta Stone (CRM modules only)
    # =====================================================
    logger.info("Phase 1: Building Rosetta Stone...")
    rosetta = RosettaStone.from_raw_modules(modules_dir)

    # Save Rosetta Stone for reference
    rosetta_path = output_dir / 'rosetta_stone.json'
    with open(rosetta_path, 'w', encoding='utf-8') as f:
        json.dump(rosetta.to_dict(), f, indent=2, ensure_ascii=False)
    logger.info(f"Rosetta Stone saved to {rosetta_path}")

    # =====================================================
    # Phase 2: Register all CRM fields in tracker
    # =====================================================
    logger.info("Phase 2: Registering fields in usage tracker...")
    tracker = UsageTracker()

    for module_name in rosetta.get_all_modules():
        for field in rosetta.get_module_fields(module_name):
            tracker.register_field(
                module=field.module,
                field_label=field.field_label,
                api_name=field.api_name,
                column_name=field.column_name,
                field_id=field.field_id,
                data_type=field.data_type,
                visible=field.visible,
            )

    initial_stats = tracker.stats()
    logger.info(f"Registered {initial_stats['total_fields']} fields "
                f"across {len(rosetta.get_all_modules())} modules")

    # =====================================================
    # Phase 3: Analyze blueprints
    # =====================================================
    logger.info("Phase 3: Analyzing blueprints...")
    bp_analyzer = BlueprintAnalyzer(rosetta, tracker)
    bp_analyzer.analyze_all(blueprints_dir)

    # Save blueprint function references for cross-referencing
    bp_func_refs = bp_analyzer.get_function_references(blueprints_dir)

    # Save unresolved fields log
    if bp_analyzer._unresolved:
        unresolved_path = output_dir / 'unresolved_blueprint_fields.json'
        with open(unresolved_path, 'w', encoding='utf-8') as f:
            json.dump(bp_analyzer._unresolved, f, indent=2)
        logger.info(f"Saved {len(bp_analyzer._unresolved)} unresolved blueprint fields")

    # =====================================================
    # Phase 4: Analyze workflows
    # =====================================================
    logger.info("Phase 4: Analyzing workflows...")
    wf_analyzer = WorkflowAnalyzer(rosetta, tracker)
    wf_analyzer.analyze_all(workflows_dir)

    # =====================================================
    # Phase 5: Analyze Deluge functions (CRM + Flow)
    # =====================================================
    logger.info("Phase 5: Analyzing Deluge functions...")
    deluge_analyzer = DelugeAnalyzer(rosetta, tracker)

    # 5a. CRM functions (always present)
    deluge_analyzer.analyze_all(functions_dir, source_prefix="Function",
                                source_product="crm")

    # 5b. Auto-discovered product functions (Flow, etc.)
    for product_name, product_dir, source_prefix in product_dirs:
        logger.info(f"  Analyzing {product_name} functions from {product_dir}...")
        deluge_analyzer.analyze_all(product_dir, source_prefix=source_prefix,
                                    source_product=product_name)

    # =====================================================
    # Phase 5c: Analyze widgets (if present)
    # =====================================================
    widgets_dir = raw_dir / 'widgets'
    if widgets_dir.exists():
        logger.info("Phase 5c: Analyzing widgets...")
        widget_analyzer = WidgetAnalyzer(rosetta, tracker)
        widget_analyzer.analyze_all(widgets_dir)
    else:
        logger.info("Phase 5c: No widgets directory found, skipping")

    # =====================================================
    # Phase 5d: Analyze Creator .ds files (if present)
    # =====================================================
    # Creator is a separate product, so its data sits alongside crm/:
    #   data/<client>/raw/creator/   (sibling to data/<client>/raw/crm/)
    creator_dir = raw_dir.parent / 'creator'
    if creator_dir.exists():
        logger.info(f"Phase 5d: Analyzing Creator apps from {creator_dir}...")
        creator_analyzer = CreatorAnalyzer(rosetta, tracker)
        creator_analyzer.analyze_all(creator_dir)
    else:
        logger.info("Phase 5d: No creator directory found, skipping")

    # =====================================================
    # Phase 6: Generate outputs
    # =====================================================
    logger.info("Phase 6: Generating outputs...")

    # Master index
    output.generate_master_index(tracker, output_dir)
    logger.info("Generated master index")

    # Module synopses
    for module in tracker.get_all_modules():
        profiles = tracker.get_module_profiles(module)
        if profiles:  # Only generate for modules with fields
            output.generate_module_synopsis(tracker, module, output_dir)
    logger.info(f"Generated {len(tracker.get_all_modules())} module synopses")

    # Detailed field pages (only for used fields to keep output manageable)
    used_fields = tracker.get_used_fields()
    for profile in used_fields:
        output.generate_field_detail(profile, output_dir)
    logger.info(f"Generated {len(used_fields)} field detail pages")

    # AI-readable JSON
    ai_path = output.generate_ai_export(tracker, output_dir)
    logger.info(f"Generated AI export: {ai_path}")

    # Visualization export
    viz_path = generate_viz_export(
        tracker, rosetta, output_dir,
        client_name=client_name,
        product="crm",
        wf_func_refs=wf_analyzer.get_function_references(workflows_dir),
        bp_func_refs=bp_func_refs,
        workflows_dir=workflows_dir,
    )
    logger.info(f"Generated viz export: {viz_path}")

    # =====================================================
    # Phase 7: Build self-contained HTML report
    # =====================================================
    logger.info("Phase 7: Building HTML report...")

    final_stats = tracker.stats()

    summary = {
        'analysis_date': datetime.now().isoformat(),
        'raw_data_dir': str(raw_dir),
        'output_dir': str(output_dir),
        'client_name': client_name,
        'elapsed_seconds': round((datetime.now() - start_time).total_seconds(), 1),
        'field_stats': final_stats,
        'blueprint_stats': bp_analyzer.stats,
        'workflow_stats': wf_analyzer.stats,
        'deluge_stats': deluge_analyzer.stats,
        'product_sources': ['crm'] + [p[0] for p in product_dirs],
    }

    html_filename = f"{client_name.lower().replace(' ', '_')}_field_analysis.html"
    html_path = output_dir / html_filename
    build_html_report(tracker, summary, html_path, client_name=client_name)

    # =====================================================
    # Save summary and finish
    # =====================================================
    summary_path = output_dir / 'analysis_summary.json'
    with open(summary_path, 'w', encoding='utf-8') as f:
        json.dump(summary, f, indent=2)

    elapsed = summary['elapsed_seconds']

    logger.info("=" * 60)
    logger.info("CRM ANALYSIS COMPLETE")
    logger.info("=" * 60)
    logger.info(f"Client: {client_name}")
    logger.info(f"Products: crm" + (", " + ", ".join(p[0] for p in product_dirs) if product_dirs else ""))
    logger.info(f"Total fields: {final_stats['total_fields']}")
    logger.info(f"  Referenced (in automation): {final_stats['referenced_fields']}")
    logger.info(f"  Unreferenced (visible, no automation): {final_stats['unreferenced_fields']}")
    logger.info(f"  Disabled (hidden in Zoho): {final_stats['disabled_fields']}")
    logger.info(f"Read references: {final_stats['total_reads']}")
    logger.info(f"Write references: {final_stats['total_writes']}")
    logger.info(f"Evaluate references: {final_stats['total_evaluations']}")
    logger.info(f"Entry references: {final_stats['total_entries']}")
    logger.info(f"Time: {elapsed:.1f}s")
    logger.info(f"Output: {output_dir}")
    logger.info(f"HTML report: {html_path}")

    # =====================================================
    # Auto-discover and run Recruit pipeline (separate output)
    # =====================================================
    recruit_raw = _find_recruit_raw(raw_dir)
    if recruit_raw:
        recruit_out = output_dir / 'recruit'
        recruit_client = f"{client_name} Recruit"
        logger.info("")
        logger.info(f"Auto-discovered recruit data at {recruit_raw}")
        run_recruit_analysis(recruit_raw, recruit_out, client_name=recruit_client)


def run_recruit_analysis(recruit_raw_dir: Path, output_dir: Path,
                         client_name: str = "Client Recruit"):
    """
    Run the Recruit field analysis pipeline (completely independent from CRM).

    Args:
        recruit_raw_dir: Path to raw recruit extraction (e.g., data/blades-recruit/raw)
        output_dir: Path to write recruit analysis results
        client_name: Display name (shown in HTML report badge)
    """
    start_time = datetime.now()
    logger.info("=" * 60)
    logger.info(f"Starting RECRUIT field analysis on {recruit_raw_dir}")
    logger.info("=" * 60)

    modules_dir = _resolve_subdir(recruit_raw_dir, 'modules', 'recruit_modules')
    blueprints_dir = _resolve_subdir(recruit_raw_dir, 'blueprints', 'recruit_blueprints')
    workflows_dir = _resolve_subdir(recruit_raw_dir, 'workflows', 'recruit_workflows')
    functions_dir = _resolve_subdir(recruit_raw_dir, 'functions', 'recruit_functions')

    # At minimum we need modules to build the Rosetta Stone
    if not modules_dir.exists() or not any(modules_dir.glob("*.json")):
        logger.warning(f"No recruit modules at {modules_dir}, skipping recruit analysis")
        return

    # Create output directory
    output_dir.mkdir(parents=True, exist_ok=True)

    # =====================================================
    # Phase 1: Build Recruit Rosetta Stone
    # =====================================================
    logger.info("Recruit Phase 1: Building Rosetta Stone from recruit modules...")
    rosetta = RosettaStone()
    rosetta.load_recruit_modules(modules_dir)

    # Save Rosetta Stone for reference
    rosetta_path = output_dir / 'rosetta_stone.json'
    with open(rosetta_path, 'w', encoding='utf-8') as f:
        json.dump(rosetta.to_dict(), f, indent=2, ensure_ascii=False)
    logger.info(f"Recruit Rosetta Stone saved to {rosetta_path}")

    # =====================================================
    # Phase 2: Register all recruit fields in tracker
    # =====================================================
    logger.info("Recruit Phase 2: Registering fields in usage tracker...")
    tracker = UsageTracker()

    for module_name in rosetta.get_all_modules():
        for field in rosetta.get_module_fields(module_name):
            tracker.register_field(
                module=field.module,
                field_label=field.field_label,
                api_name=field.api_name,
                column_name=field.column_name,
                field_id=field.field_id,
                data_type=field.data_type,
                visible=field.visible,
            )

    initial_stats = tracker.stats()
    logger.info(f"Registered {initial_stats['total_fields']} recruit fields "
                f"across {len(rosetta.get_all_modules())} modules")

    # =====================================================
    # Phase 3: Analyze recruit blueprints
    # =====================================================
    recruit_bp_analyzer = None
    if blueprints_dir.exists() and (blueprints_dir / 'detail').exists():
        logger.info("Recruit Phase 3: Analyzing recruit blueprints...")
        recruit_bp_analyzer = RecruitBlueprintAnalyzer(rosetta, tracker)
        recruit_bp_analyzer.analyze_all(blueprints_dir)
    else:
        logger.info("Recruit Phase 3: No blueprint data found, skipping")

    # =====================================================
    # Phase 4: Analyze recruit workflows
    # =====================================================
    recruit_wf_analyzer = None
    if workflows_dir.exists() and any(workflows_dir.glob("*.json")):
        logger.info("Recruit Phase 4: Analyzing recruit workflows...")
        recruit_wf_analyzer = RecruitWorkflowAnalyzer(rosetta, tracker)
        recruit_wf_analyzer.analyze_all(workflows_dir)
    else:
        logger.info("Recruit Phase 4: No workflow data found, skipping")

    # =====================================================
    # Phase 5: Analyze recruit Deluge functions
    # =====================================================
    deluge_analyzer = None
    if functions_dir.exists() and any(functions_dir.glob("*.txt")):
        logger.info("Recruit Phase 5: Analyzing recruit Deluge functions...")
        deluge_analyzer = DelugeAnalyzer(rosetta, tracker)
        deluge_analyzer.analyze_all(functions_dir, source_prefix="Recruit Function",
                                    source_product="recruit")
    else:
        logger.info("Recruit Phase 5: No function data found, skipping")

    # =====================================================
    # Phase 6: Generate outputs
    # =====================================================
    logger.info("Recruit Phase 6: Generating outputs...")

    # Master index
    output.generate_master_index(tracker, output_dir)
    logger.info("Generated recruit master index")

    # Module synopses
    for module in tracker.get_all_modules():
        profiles = tracker.get_module_profiles(module)
        if profiles:
            output.generate_module_synopsis(tracker, module, output_dir)
    logger.info(f"Generated {len(tracker.get_all_modules())} recruit module synopses")

    # Detailed field pages (only for used fields)
    used_fields = tracker.get_used_fields()
    for profile in used_fields:
        output.generate_field_detail(profile, output_dir)
    logger.info(f"Generated {len(used_fields)} recruit field detail pages")

    # AI-readable JSON
    ai_path = output.generate_ai_export(tracker, output_dir)
    logger.info(f"Generated recruit AI export: {ai_path}")

    # Visualization export
    recruit_wf_refs = recruit_wf_analyzer.get_function_references(workflows_dir) if recruit_wf_analyzer else []
    viz_path = generate_viz_export(
        tracker, rosetta, output_dir,
        client_name=client_name,
        product="recruit",
        wf_func_refs=recruit_wf_refs,
        bp_func_refs=None,  # recruit blueprint analyzer has no get_function_references
        workflows_dir=workflows_dir,
    )
    logger.info(f"Generated recruit viz export: {viz_path}")


    # =====================================================
    # Phase 7: Build self-contained HTML report
    # =====================================================
    logger.info("Recruit Phase 7: Building HTML report...")

    final_stats = tracker.stats()

    summary = {
        'analysis_date': datetime.now().isoformat(),
        'raw_data_dir': str(recruit_raw_dir),
        'output_dir': str(output_dir),
        'client_name': client_name,
        'elapsed_seconds': round((datetime.now() - start_time).total_seconds(), 1),
        'field_stats': final_stats,
        'blueprint_stats': recruit_bp_analyzer.stats if recruit_bp_analyzer else {},
        'workflow_stats': recruit_wf_analyzer.stats if recruit_wf_analyzer else {},
        'deluge_stats': deluge_analyzer.stats if deluge_analyzer else {},
        'product_sources': ['recruit'],
    }

    html_filename = f"{client_name.lower().replace(' ', '_')}_field_analysis.html"
    html_path = output_dir / html_filename
    build_html_report(tracker, summary, html_path, client_name=client_name)

    # =====================================================
    # Save summary and finish
    # =====================================================
    summary_path = output_dir / 'analysis_summary.json'
    with open(summary_path, 'w', encoding='utf-8') as f:
        json.dump(summary, f, indent=2)

    elapsed = summary['elapsed_seconds']

    logger.info("=" * 60)
    logger.info("RECRUIT ANALYSIS COMPLETE")
    logger.info("=" * 60)
    logger.info(f"Client: {client_name}")
    logger.info(f"Total fields: {final_stats['total_fields']}")
    logger.info(f"  Referenced (in automation): {final_stats['referenced_fields']}")
    logger.info(f"  Unreferenced (visible, no automation): {final_stats['unreferenced_fields']}")
    logger.info(f"  Disabled (hidden in Zoho): {final_stats['disabled_fields']}")
    logger.info(f"Read references: {final_stats['total_reads']}")
    logger.info(f"Write references: {final_stats['total_writes']}")
    logger.info(f"Evaluate references: {final_stats['total_evaluations']}")
    logger.info(f"Entry references: {final_stats['total_entries']}")
    logger.info(f"Time: {elapsed:.1f}s")
    logger.info(f"Output: {output_dir}")
    logger.info(f"HTML report: {html_path}")


def _is_recruit_data(raw_dir: Path) -> bool:
    """Detect if raw_dir contains recruit data (vs CRM data)."""
    # New layout: directory name is the app indicator
    if raw_dir.name == 'recruit':
        return True
    # Legacy layout: recruit used prefixed subdirs
    has_recruit = (raw_dir / 'recruit_modules').exists()
    has_crm = (raw_dir / 'modules').exists()
    return has_recruit and not has_crm


if __name__ == '__main__':
    print("NOTE: This entry point is deprecated. Use analyze.py instead:")
    print("  python analyze.py --client blades --app crm")
    print("  python analyze.py --client blades --app recruit")
    print("  python analyze.py --client blades --app all")
    print()

    if len(sys.argv) < 3:
        print("Legacy usage: python -m src.analyzers.main <raw_data_dir> <output_dir> [client_name]")
        sys.exit(1)

    raw_dir = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    name = sys.argv[3] if len(sys.argv) > 3 else raw_dir.parent.name

    if _is_recruit_data(raw_dir):
        run_recruit_analysis(raw_dir, out_dir, client_name=name)
    else:
        run_analysis(raw_dir, out_dir, client_name=name)
