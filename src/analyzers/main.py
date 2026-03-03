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
  Given raw_dir = data/blades/raw, the pipeline looks for sibling
  product extractions following the save_curl.py naming convention:
    data/blades-flow/raw/flow_functions/        (analyzed with CRM)
    data/blades-recruit/raw/                    (separate pipeline)
  No copying required. Just extract each product and run the analyzer.

Output:
  CRM    -> output/blades/blades_field_analysis.html
  Recruit -> output/blades-recruit/blades_recruit_field_analysis.html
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
from .recruit.blueprint_analyzer import RecruitBlueprintAnalyzer
from .recruit.workflow_analyzer import RecruitWorkflowAnalyzer
from . import output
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
        'suffix': 'flow',
        'subdir': 'flow_functions',
        'prefix': 'Flow Function',
    },
    # Future products that share CRM field space go here, e.g.:
    # 'desk': {
    #     'suffix': 'desk',
    #     'subdir': 'desk_functions',
    #     'prefix': 'Desk Function',
    # },
}


def discover_product_dirs(raw_dir: Path) -> list:
    """
    Auto-discover sibling product extraction directories for CRM Deluge analysis.

    Given raw_dir = data/blades/raw, derives:
      data_root = data/
      base_client = blades
    Then checks for each product in PRODUCT_SOURCES:
      data/blades-flow/raw/flow_functions/

    Returns list of (product_name, functions_dir, source_prefix) tuples.
    """
    # raw_dir = data/blades/raw  ->  client_dir = data/blades
    client_dir = raw_dir.parent
    data_root = client_dir.parent
    base_client = client_dir.name  # "blades"

    found = []
    for product, cfg in PRODUCT_SOURCES.items():
        sibling = data_root / f"{base_client}-{cfg['suffix']}" / 'raw' / cfg['subdir']
        if sibling.exists() and any(sibling.glob("*.txt")):
            found.append((product, sibling, cfg['prefix']))
            logger.info(f"  Auto-discovered {product}: {sibling}")
        else:
            logger.debug(f"  No {product} data at {sibling}")

    return found


def _find_recruit_raw(raw_dir: Path) -> Path | None:
    """
    Find the recruit raw data directory as a sibling of the CRM extraction.

    Given raw_dir = data/blades/raw, looks for data/blades-recruit/raw/.
    Returns the path if it exists and has at least one recognized subdirectory,
    otherwise None.
    """
    client_dir = raw_dir.parent
    data_root = client_dir.parent
    base_client = client_dir.name

    recruit_raw = data_root / f"{base_client}-recruit" / 'raw'
    if not recruit_raw.exists():
        return None

    # Check for at least one recruit data directory
    subdirs = ['recruit_modules', 'recruit_blueprints', 'recruit_workflows', 'recruit_functions']
    if any((recruit_raw / sd).exists() for sd in subdirs):
        return recruit_raw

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
        recruit_out = output_dir.parent / f"{output_dir.name}-recruit"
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

    modules_dir = recruit_raw_dir / 'recruit_modules'
    blueprints_dir = recruit_raw_dir / 'recruit_blueprints'
    workflows_dir = recruit_raw_dir / 'recruit_workflows'
    functions_dir = recruit_raw_dir / 'recruit_functions'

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
    has_recruit = (raw_dir / 'recruit_modules').exists()
    has_crm = (raw_dir / 'modules').exists()
    return has_recruit and not has_crm


if __name__ == '__main__':
    if len(sys.argv) < 3:
        print("Usage: python -m src.main <raw_data_dir> <output_dir> [client_name]")
        print()
        print("Example:")
        print("  python -m src.main data/blades/raw output/blades Blades")
        print()
        print("The pipeline auto-discovers sibling product extractions:")
        print("  data/blades/raw/           <- CRM (required)")
        print("  data/blades-recruit/raw/   <- Recruit (separate report, auto-detected)")
        print("  data/blades-flow/raw/      <- Flow (analyzed with CRM, auto-detected)")
        print()
        print("Output:")
        print("  output/blades/                 <- CRM analysis + HTML report")
        print("  output/blades-recruit/         <- Recruit analysis + HTML report")
        print()
        print("You can also run recruit directly:")
        print("  python -m src.analyzers.main data/blades-recruit/raw output/blades-recruit Blades-Recruit")
        print()
        print("Just run save_curl.py for each product, extract, then analyze.")
        sys.exit(1)

    raw_dir = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    name = sys.argv[3] if len(sys.argv) > 3 else raw_dir.parent.name

    if _is_recruit_data(raw_dir):
        run_recruit_analysis(raw_dir, out_dir, client_name=name)
    else:
        run_analysis(raw_dir, out_dir, client_name=name)
