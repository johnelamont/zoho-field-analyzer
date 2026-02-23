"""
Zoho Field Analyzer - Command Reference

Context-aware: scans your data/ and config/ directories to show
what's available for each client and what commands to run next.

Run:  python help.py                Show overview + client status
      python help.py status         Detailed per-client status
      python help.py extract        Extraction commands
      python help.py analyze        Analysis commands
      python help.py setup          Credential setup
      python help.py products       Multi-product guide
      python help.py data           Directory structure
      python help.py all            Everything
"""
import sys
import os
from pathlib import Path

# =====================================================
# Color helpers
# =====================================================
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[36m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
MAGENTA = "\033[35m"
RED = "\033[31m"
RESET = "\033[0m"

CHECK = f"{GREEN}OK{RESET}"
MISSING = f"{RED}--{RESET}"


def heading(text):
    return f"\n{BOLD}{CYAN}{'=' * 64}{RESET}\n{BOLD}{CYAN}  {text}{RESET}\n{BOLD}{CYAN}{'=' * 64}{RESET}"


def section(text):
    return f"\n{BOLD}{GREEN}{text}{RESET}\n{DIM}{'-' * 44}{RESET}"


def cmd(text):
    return f"  {YELLOW}{text}{RESET}"


def note(text):
    return f"  {DIM}{text}{RESET}"


def example(desc, command):
    return f"  {DIM}# {desc}{RESET}\n  {YELLOW}{command}{RESET}"


# =====================================================
# Product registry -- single source of truth
# =====================================================

PRODUCTS = {
    'crm': {
        'suffix': None,
        'dirs': ['modules', 'blueprints', 'workflows', 'functions'],
        'extract_cmd': 'modules workflows blueprints functions',
        'extract_flags': '',
        'cred_domain': 'crm.zoho.com',
    },
    'recruit': {
        'suffix': 'recruit',
        'dirs': ['recruit_functions', 'recruit_modules', 'recruit_workflows'],
        'extract_cmd': 'recruit_functions recruit_modules recruit_workflows',
        'extract_flags': '',
        'cred_domain': 'recruit.zoho.com',
    },
    'flow': {
        'suffix': 'flow',
        'dirs': ['flow_functions', 'flow_flows'],
        'extract_cmd': 'flow_functions flow_flows',
        'extract_flags': '',
        'cred_domain': 'flow.zoho.com',
    },
}


# =====================================================
# Filesystem scanning
# =====================================================

def find_project_root():
    """Find project root by looking for config/ or data/ directory."""
    for d in [Path('.'), Path('..'), Path('../..')]:
        if (d / 'config').is_dir() or (d / 'data').is_dir():
            return d.resolve()
    return Path('.').resolve()


def client_key(base, product):
    """Build the client key: 'blades' or 'blades-recruit'."""
    suffix = PRODUCTS[product]['suffix']
    return f"{base}-{suffix}" if suffix else base


def get_base_client(dirname):
    """Extract base client name from 'blades-recruit' -> 'blades'."""
    for pname, pcfg in PRODUCTS.items():
        if pcfg['suffix'] and dirname.endswith(f"-{pcfg['suffix']}"):
            return dirname[:-(len(pcfg['suffix']) + 1)], pname
    return dirname, 'crm'


def scan_clients(root):
    """
    Scan project for all clients and their status.

    Returns: {
        'blades': {
            'crm':     {'config': bool, 'dirs': {'modules': 15, ...}, 'output': bool},
            'recruit': {'config': bool, 'dirs': {'recruit_functions': 23}},
            ...
        }
    }
    """
    data_dir = root / 'data'
    config_dir = root / 'config'
    output_dir = root / 'output'
    clients = {}

    def ensure(base, product):
        if base not in clients:
            clients[base] = {}
        if product not in clients[base]:
            clients[base][product] = {'config': False, 'dirs': {}, 'output': False}

    # Scan config/*.yaml
    if config_dir.is_dir():
        for yf in sorted(config_dir.glob('*.yaml')):
            if yf.stem == 'client_template':
                continue
            base, product = get_base_client(yf.stem)
            ensure(base, product)
            clients[base][product]['config'] = True

    # Scan data/*/raw/
    if data_dir.is_dir():
        for d in sorted(data_dir.iterdir()):
            if not d.is_dir():
                continue
            base, product = get_base_client(d.name)
            ensure(base, product)
            raw = d / 'raw'
            if raw.is_dir():
                for subdir in raw.iterdir():
                    if subdir.is_dir():
                        count = sum(1 for f in subdir.iterdir() if f.is_file())
                        clients[base][product]['dirs'][subdir.name] = count

    # Scan output/ for HTML reports
    if output_dir.is_dir():
        for d in sorted(output_dir.iterdir()):
            if not d.is_dir():
                continue
            base = d.name
            if base in clients:
                ensure(base, 'crm')
                if list(d.glob('*_field_analysis.html')):
                    clients[base]['crm']['output'] = True

    return clients


# =====================================================
# Client status display
# =====================================================

def show_client_table(clients):
    """Compact table: one row per client showing all products."""
    if not clients:
        print(f"\n  {RED}No clients found.{RESET}")
        print(f"  Run: {YELLOW}python save_curl.py <client_name>{RESET}\n")
        return

    # Header
    print(f"\n  {BOLD}{'Client':<16} {'CRM':<22} {'Recruit':<22} {'Flow':<22} {'Report'}{RESET}")
    print(f"  {'-' * 90}")

    for base in sorted(clients.keys()):
        parts = []
        parts.append(f"  {BOLD}{base:<16}{RESET}")

        for pname in ['crm', 'recruit', 'flow']:
            pdata = clients[base].get(pname, {})
            expected = PRODUCTS[pname]['dirs']

            if not pdata or (not pdata.get('config') and not pdata.get('dirs')):
                parts.append(f"{DIM}{'--':<22}{RESET}")
                continue

            dir_counts = []
            for dirname in expected:
                count = pdata.get('dirs', {}).get(dirname, -1)
                if count < 0:
                    dir_counts.append(f"{RED}--{RESET}")
                elif count == 0:
                    dir_counts.append(f"{RED}0{RESET}")
                else:
                    dir_counts.append(f"{GREEN}{count}{RESET}")

            cell = '/'.join(dir_counts)
            if pdata.get('config'):
                cell += f" {DIM}cfg{RESET}"
            parts.append(f"{cell:<33}")  # extra width for ANSI codes

        # Report column
        crm = clients[base].get('crm', {})
        if crm.get('output'):
            parts.append(f"{GREEN}YES{RESET}")
        else:
            parts.append(f"{DIM}--{RESET}")

        print(''.join(parts))

    # Legend
    print(f"\n  {DIM}CRM columns: modules/blueprints/workflows/functions")
    print(f"  Recruit: recruit_functions/recruit_modules/recruit_workflows")
    print(f"  Flow: flow_functions/flow_flows")
    print(f"  Numbers = file count. {GREEN}N{RESET} = extracted. {RED}--{RESET} = missing.{RESET}")


def show_client_detail(clients):
    """Detailed per-client view with next-step commands."""
    if not clients:
        print(f"\n  {RED}No clients found.{RESET}")
        print(f"  Run: {YELLOW}python save_curl.py <client_name>{RESET}\n")
        return

    for base in sorted(clients.keys()):
        products = clients[base]
        print(f"\n{BOLD}{CYAN}  Client: {base}{RESET}")
        print(f"  {DIM}{'=' * 56}{RESET}")

        for pname in ['crm', 'recruit', 'flow']:
            pdata = products.get(pname, {})
            key = client_key(base, pname)
            expected = PRODUCTS[pname]['dirs']
            has_config = pdata.get('config', False) if pdata else False
            has_any_data = any(pdata.get('dirs', {}).get(d, 0) > 0 for d in expected) if pdata else False

            # Skip products with nothing at all
            if not pdata and pname != 'crm':
                continue

            label = pname.upper()
            print(f"\n    {BOLD}{label}{RESET} ({key})")

            # Config
            print(f"      Config:  {CHECK if has_config else MISSING}  {DIM}config/{key}.yaml{RESET}")

            # Dirs
            missing_dirs = []
            for dirname in expected:
                count = pdata.get('dirs', {}).get(dirname, -1) if pdata else -1
                if count < 0:
                    print(f"      {dirname + ':':<24} {MISSING}")
                    missing_dirs.append(dirname)
                elif count == 0:
                    print(f"      {dirname + ':':<24} {RED}empty{RESET}")
                    missing_dirs.append(dirname)
                else:
                    print(f"      {dirname + ':':<24} {GREEN}{count} files{RESET}")

            # Report (CRM only)
            if pname == 'crm':
                has_output = pdata.get('output', False) if pdata else False
                print(f"      Report:                {CHECK if has_output else MISSING}  {DIM}output/{base}/{RESET}")

            # Next action
            if not has_config:
                print(f"\n      {YELLOW}Next -> python save_curl.py {key}{RESET}")
            elif missing_dirs:
                extract_list = ' '.join(missing_dirs)
                print(f"\n      {YELLOW}Next -> python -m src.extractors.main --client {key} --extract {extract_list}{RESET}")
            elif pname == 'crm' and not pdata.get('output', False):
                print(f"\n      {YELLOW}Next -> python -m src.analyzers.main data/{base}/raw output/{base} {base.title()}{RESET}")
            else:
                print(f"\n      {GREEN}Complete!{RESET}")

        # Suggest products not yet started
        missing_products = []
        for pname in ['recruit', 'flow']:
            if pname not in products:
                suffix = PRODUCTS[pname]['suffix']
                domain = PRODUCTS[pname]['cred_domain']
                missing_products.append((pname, suffix, domain))

        if missing_products:
            print(f"\n    {DIM}Not yet set up:{RESET}")
            for pname, suffix, domain in missing_products:
                print(f"      {pname}: {YELLOW}python save_curl.py {base}-{suffix}{RESET}  {DIM}(creds from {domain}){RESET}")

    print()


# =====================================================
# Help topics
# =====================================================

def show_overview(root=None, clients=None):
    print(heading("ZOHO FIELD ANALYZER - COMMAND REFERENCE"))
    print(f"""
{BOLD}Three-step workflow:{RESET}

  {MAGENTA}1. SETUP{RESET}     Save credentials from browser DevTools
  {MAGENTA}2. EXTRACT{RESET}   Pull raw data from Zoho APIs
  {MAGENTA}3. ANALYZE{RESET}   Generate field analysis + HTML report

{BOLD}Quick start:{RESET}

  {YELLOW}python save_curl.py acme{RESET}                   {DIM}# Save CRM creds{RESET}
  {YELLOW}python save_curl.py acme-recruit{RESET}            {DIM}# Save Recruit creds (optional){RESET}
  {YELLOW}python -m src.extractors.main --client acme --extract modules workflows blueprints functions{RESET}
  {YELLOW}python -m src.extractors.main --client acme-recruit --extract recruit_functions recruit_modules recruit_workflows{RESET}
  {YELLOW}python -m src.analyzers.main data/acme/raw output/acme Acme{RESET}

{BOLD}Help topics:{RESET}

  {YELLOW}python help.py{RESET}             This overview + client summary
  {YELLOW}python help.py status{RESET}      Detailed per-client status & next steps
  {YELLOW}python help.py setup{RESET}       Credential setup & configuration
  {YELLOW}python help.py extract{RESET}     All extraction commands
  {YELLOW}python help.py analyze{RESET}     Analysis pipeline & output files
  {YELLOW}python help.py products{RESET}    Multi-product guide (Recruit, Flow)
  {YELLOW}python help.py data{RESET}        Directory structure reference
  {YELLOW}python help.py all{RESET}         Show everything""")

    if clients:
        show_client_table(clients)
        print(f"\n  {DIM}Run 'python help.py status' for next-step commands{RESET}")
    else:
        print(f"\n  {DIM}No clients found. Run 'python save_curl.py <name>' to start.{RESET}")
    print()


def show_status(root, clients):
    print(heading("CLIENT STATUS - Detailed"))
    show_client_detail(clients)


def show_setup():
    print(heading("SETUP - Credentials & Configuration"))

    print(section("Step 1: Capture credentials from browser"))
    print(f"""
  For each Zoho product, open it in Chrome and capture a cURL:

  {BOLD}CRM:{RESET}        Open crm.zoho.com      -> DevTools -> Network
  {BOLD}Recruit:{RESET}    Open recruit.zoho.com   -> DevTools -> Network
  {BOLD}Flow:{RESET}       Open flow.zoho.com      -> DevTools -> Network

  Find a successful API request (200), right-click -> Copy as cURL
""")

    print(section("Step 2: Save credentials"))
    print(f"""
  {BOLD}Convention: <client> for CRM, <client>-<product> for others{RESET}

{example("CRM credentials", "python save_curl.py blades")}
{example("Recruit credentials", "python save_curl.py blades-recruit")}
{example("Flow credentials", "python save_curl.py blades-flow")}

  Credentials saved to: config/<client_name>.yaml
""")

    print(section("Step 3: Test connection"))
    print(f"""
{example("Test CRM", "python -m src.extractors.main --client blades --test")}
{example("Test Recruit", "python -m src.extractors.main --client blades-recruit --test")}
{example("Test Flow", "python -m src.extractors.main --client blades-flow --test")}
""")


def show_extract():
    print(heading("EXTRACT - Pull data from Zoho APIs"))

    print(section("CRM (required for analysis)"))
    print(f"""
{example("All at once", "python -m src.extractors.main --client acme --extract modules workflows blueprints functions")}

{example("One at a time", "python -m src.extractors.main --client acme --extract modules")}
{cmd("python -m src.extractors.main --client acme --extract workflows")}
{cmd("python -m src.extractors.main --client acme --extract blueprints --with-transitions")}
{cmd("python -m src.extractors.main --client acme --extract functions")}
""")

    print(section("Recruit"))
    print(f"""
{example("Save creds first (from recruit.zoho.com)", "python save_curl.py acme-recruit")}
{note("Copy as cURL from PageLayout.do, WorkFlowRule.do, or CustomModule.do in DevTools")}

{example("Extract Deluge functions", "python -m src.extractors.main --client acme-recruit --extract recruit_functions")}

{example("Extract module field configs", "python -m src.extractors.main --client acme-recruit --extract recruit_modules")}

{example("Extract workflow rules", "python -m src.extractors.main --client acme-recruit --extract recruit_workflows")}

{example("Extract all", "python -m src.extractors.main --client acme-recruit --extract recruit_functions recruit_modules recruit_workflows")}
""")

    print(section("Flow"))
    print(f"""
{example("Save creds first (from flow.zoho.com)", "python save_curl.py acme-flow")}
{note("Copy as cURL from any flow.zoho.com page in DevTools")}

{example("Extract Deluge functions", "python -m src.extractors.main --client acme-flow --extract flow_functions")}

{example("Extract flow workflows", "python -m src.extractors.main --client acme-flow --extract flow_flows")}

{example("Extract both", "python -m src.extractors.main --client acme-flow --extract flow_functions flow_flows")}
""")

    print(section("Blueprint options"))
    print(f"""
{example("With transition details (recommended)", "python -m src.extractors.main --client acme --extract blueprints --with-transitions")}

{example("Single blueprint by ID", "python -m src.extractors.main --client acme --extract blueprints --blueprint-id <ID> --blueprint-module <Module> --with-transitions")}
""")

    print(section("Extractor reference"))
    print(f"""
  {BOLD}Extractor           Product    --client value     Curl from{RESET}
  {'-' * 78}
  modules             CRM        acme               crm.zoho.com
  workflows           CRM        acme               crm.zoho.com
  blueprints          CRM        acme               crm.zoho.com
  functions           CRM        acme               crm.zoho.com
  recruit_functions   Recruit    acme-recruit       recruit.zoho.com (any endpoint)
  recruit_modules     Recruit    acme-recruit       recruit.zoho.com (PageLayout.do)
  recruit_workflows   Recruit    acme-recruit       recruit.zoho.com (WorkFlowRule.do)
  flow_functions      Flow       acme-flow          flow.zoho.com (any endpoint)
  flow_flows          Flow       acme-flow          flow.zoho.com (any endpoint)
""")


def show_analyze():
    print(heading("ANALYZE - Generate field analysis & reports"))

    print(section("Run analysis"))
    print(f"""
{example("Basic (auto-discovers Recruit/Flow)", "python -m src.analyzers.main data/acme/raw output/acme Acme")}

  {BOLD}Arguments:{RESET}
    raw_data_dir   Path to CRM raw data    {DIM}data/<client>/raw{RESET}
    output_dir     Where to write results   {DIM}output/<client>{RESET}
    client_name    Display name             {DIM}Acme, Blades, etc.{RESET}
""")

    print(section("Auto-discovery"))
    print(f"""
  The analyzer automatically finds sibling product data.
  {BOLD}No copying required.{RESET}

  Given: data/acme/raw
  Finds:
    data/acme-recruit/raw/recruit_functions/  {DIM}-> "Recruit Function: ..."{RESET}
    data/acme-flow/raw/flow_functions/        {DIM}-> "Flow Function: ..."{RESET}

  Log output:
    {DIM}Auto-discovered recruit: data/acme-recruit/raw/recruit_functions{RESET}
    {DIM}Auto-discovered flow: data/acme-flow/raw/flow_functions{RESET}
""")

    print(section("Pipeline"))
    print(f"""
  Phase 1  Build Rosetta Stone        {DIM}field name mapping{RESET}
  Phase 2  Register fields            {DIM}disabled/visible/referenced{RESET}
  Phase 3  Analyze blueprints         {DIM}entries, writes, evaluations{RESET}
  Phase 4  Analyze workflows          {DIM}criteria -> evaluations, updates -> writes{RESET}
  Phase 5  Analyze Deluge functions   {DIM}reads vs evaluations vs writes{RESET}
           + Recruit functions        {DIM}auto-discovered, tagged "Recruit Function"{RESET}
           + Flow functions           {DIM}auto-discovered, tagged "Flow Function"{RESET}
  Phase 6  Generate markdown/JSON     {DIM}per-module, per-field, AI export{RESET}
  Phase 7  Build HTML report          {DIM}self-contained interactive viewer{RESET}
""")

    print(section("Field classification"))
    print(f"""
  {GREEN}Referenced{RESET}      Visible + used in automation
  {YELLOW}Unreferenced{RESET}   Visible + not in any automation
  {RED}Disabled{RESET}       Hidden (available_in_user_layout = false)

  Usage types:
    {BOLD}Read{RESET}        Value retrieved     {DIM}email = record.get("Email"){RESET}
    {BOLD}Evaluate{RESET}    Tested in condition  {DIM}if(record.get("Stage") == "Won"){RESET}
    {BOLD}Write{RESET}       Value updated        {DIM}map.put("Stage", "Closed"){RESET}
    {BOLD}Entry{RESET}       Manual input         {DIM}blueprint transition form field{RESET}

  Source products shown with badges:
    {DIM}Function: Calculate_Score{RESET}            {DIM}(CRM - no badge){RESET}
    {DIM}Recruit Function: Score_Candidate{RESET}    {DIM}(blue "recruit" badge){RESET}
    {DIM}Flow Function: Sync_Records{RESET}          {DIM}(gold "flow" badge){RESET}
""")

    print(section("Output files"))
    print(f"""
  output/<client>/
    <client>_field_analysis.html   {DIM}Interactive HTML report{RESET}
    field_analysis.json            {DIM}AI-readable export{RESET}
    rosetta_stone.json             {DIM}Field name mapping{RESET}
    analysis_summary.json          {DIM}Stats and metadata{RESET}
    master_index.md                {DIM}Module overview{RESET}
    modules/                       {DIM}Per-module markdown{RESET}
    fields/                        {DIM}Per-field detail pages{RESET}
""")


def show_products():
    print(heading("MULTI-PRODUCT SETUP"))

    print(section("Supported Zoho products"))
    print(f"""
  {BOLD}Product    Suffix       Credentials From          Extractors{RESET}
  {'-' * 78}
  CRM        (none)       crm.zoho.com              functions, modules, workflows, blueprints
  Recruit    -recruit     recruit.zoho.com          recruit_functions, recruit_modules, recruit_workflows
  Flow       -flow        flow.zoho.com             flow_functions, flow_flows
""")

    print(section("Complete workflow for a new client"))
    print(f"""
  Replace 'acme' with your client name.

  {BOLD}1. Save credentials:{RESET}
{cmd("python save_curl.py acme                  # CRM")}
{cmd("python save_curl.py acme-recruit           # Recruit (if applicable)")}
{cmd("python save_curl.py acme-flow              # Flow (if applicable)")}

  {BOLD}2. Extract CRM:{RESET}
{cmd("python -m src.extractors.main --client acme --extract modules workflows blueprints functions")}

  {BOLD}3. Extract Recruit:{RESET}
{cmd("python -m src.extractors.main --client acme-recruit --extract recruit_functions recruit_modules recruit_workflows")}

  {BOLD}4. Extract Flow:{RESET}
{cmd("python -m src.extractors.main --client acme-flow --extract flow_functions flow_flows")}

  {BOLD}5. Analyze (discovers everything automatically):{RESET}
{cmd("python -m src.analyzers.main data/acme/raw output/acme Acme")}
""")

    print(section("Adding a future Zoho product"))
    print(f"""
  To add Desk, Creator, etc.:

  1. Create extractor: src/extractors/desk/functions.py
  2. Add to PRODUCT_SOURCES in src/analyzers/main.py:
     {YELLOW}'desk': {{'suffix': 'desk', 'subdir': 'desk_functions', 'prefix': 'Desk Function'}},{RESET}
  3. Add to PRODUCTS in help.py for status tracking
  4. Save creds & extract:
{cmd("python save_curl.py acme-desk")}
{cmd("python -m src.extractors.main --client acme-desk --extract desk_functions")}
  5. Re-run analysis (auto-discovers the new product)
""")


def show_data():
    print(heading("DATA DIRECTORY STRUCTURE"))
    print(f"""
  {BOLD}Naming convention:{RESET}
    <client>             CRM base         {DIM}blades{RESET}
    <client>-recruit     Zoho Recruit      {DIM}blades-recruit{RESET}
    <client>-flow        Zoho Flow         {DIM}blades-flow{RESET}

  {BOLD}config/{RESET}
    blades.yaml                      {DIM}CRM credentials{RESET}
    blades-recruit.yaml              {DIM}Recruit credentials{RESET}
    blades-flow.yaml                 {DIM}Flow credentials{RESET}

  {BOLD}data/{RESET}
    {BOLD}blades/{RESET}                          {DIM}CRM{RESET}
      raw/
        modules/                     {DIM}.json{RESET}
        blueprints/                  {DIM}.json{RESET}
        workflows/                   {DIM}.json{RESET}
        functions/                   {DIM}.txt{RESET}

    {BOLD}blades-recruit/{RESET}                  {DIM}Recruit{RESET}
      raw/
        recruit_functions/           {DIM}.txt Deluge functions{RESET}
        recruit_modules/             {DIM}.json module field configs{RESET}
        recruit_workflows/           {DIM}.json workflow rules{RESET}

    {BOLD}blades-flow/{RESET}                     {DIM}Flow{RESET}
      raw/
        flow_functions/              {DIM}.txt Deluge functions{RESET}
        flow_flows/                  {DIM}.json flow workflows{RESET}

  {BOLD}output/{RESET}
    {BOLD}blades/{RESET}
      blades_field_analysis.html     {DIM}Main deliverable{RESET}
      field_analysis.json            {DIM}AI export{RESET}
      rosetta_stone.json             {DIM}Name mapping{RESET}
      analysis_summary.json          {DIM}Run stats{RESET}
      modules/                       {DIM}Per-module md{RESET}
      fields/                        {DIM}Per-field md{RESET}
""")


def show_all(root, clients):
    show_overview(root, clients)
    show_status(root, clients)
    show_setup()
    show_extract()
    show_analyze()
    show_products()
    show_data()


# =====================================================
# Entry point
# =====================================================

TOPICS_STATIC = {
    'setup': show_setup,
    'extract': show_extract,
    'analyze': show_analyze,
    'analysis': show_analyze,
    'products': show_products,
    'multi': show_products,
    'data': show_data,
    'dirs': show_data,
}

TOPICS_WITH_CONTEXT = {
    'status': show_status,
    'all': show_all,
}


if __name__ == '__main__':
    try:
        os.system('')  # Enable ANSI on Windows
    except Exception:
        pass

    root = find_project_root()
    clients = scan_clients(root)

    if len(sys.argv) < 2:
        show_overview(root, clients)
    else:
        topic = sys.argv[1].lower().strip('-')
        if topic in ('help', 'h', '?'):
            show_overview(root, clients)
        elif topic in TOPICS_STATIC:
            TOPICS_STATIC[topic]()
        elif topic in TOPICS_WITH_CONTEXT:
            TOPICS_WITH_CONTEXT[topic](root, clients)
        else:
            print(f"{RED}Unknown topic: {sys.argv[1]}{RESET}")
            all_topics = sorted(set(list(TOPICS_STATIC) + list(TOPICS_WITH_CONTEXT)))
            print(f"Available: {', '.join(all_topics)}")
            sys.exit(1)
