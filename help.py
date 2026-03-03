"""
Zoho Field Analyzer - Command Reference

Context-aware: scans your data/ and config/ directories to show
what's available for each client and what commands to run next.

=== QUICK REFERENCE ===

  General help:
    python help.py                     Overview + client status
    python help.py status              Detailed per-client status
    python help.py setup               Credential setup guide
    python help.py extract             All extraction commands
    python help.py analyze             Analysis commands
    python help.py products            Multi-product guide
    python help.py data                Directory structure
    python help.py all                 Everything

  Targeted help (4 dimensions: Client, Action, App, Type):
    python help.py <client> <action> [app] [type...]

    Not all actions use all dimensions:
      save_curl  = Client + App only        (creds cover the whole app)
      extract    = Client + App + Type      (pick which metadata to pull)
      analyze    = Client + App only        (runs full pipeline)
      setup      = Client + App only        (same as save_curl)
      status     = Client only              (shows everything)

  Examples:
    python help.py blades save_curl recruit           # creds for all of Recruit
    python help.py blades extract recruit modules     # just Recruit modules
    python help.py blades extract recruit --all       # all Recruit metadata
    python help.py lamont analyze crm                 # run CRM analysis
    python help.py blades extract crm functions workflows
    python help.py blades status

  Shorthand (app defaults to crm):
    python help.py blades extract modules        # same as: blades extract crm modules
    python help.py blades extract --all          # same as: blades extract crm --all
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
        'dirs': ['recruit_functions', 'recruit_modules', 'recruit_workflows', 'recruit_blueprints'],
        'extract_cmd': 'recruit_functions recruit_modules recruit_workflows recruit_blueprints',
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
    'analytics': {
        'suffix': 'analytics',
        'dirs': ['analytics_workspaces'],
        'extract_cmd': 'analytics_workspaces',
        'extract_flags': '',
        'cred_domain': 'analytics.zoho.com',
    },
}

# Canonical metadata types per product
# Maps the human-friendly type name -> extractor name used by the CLI
EXTRACTOR_MAP = {
    'crm': {
        'modules': 'modules',
        'workflows': 'workflows',
        'blueprints': 'blueprints',
        'functions': 'functions',
    },
    'recruit': {
        'modules': 'recruit_modules',
        'workflows': 'recruit_workflows',
        'blueprints': 'recruit_blueprints',
        'functions': 'recruit_functions',
    },
    'flow': {
        'functions': 'flow_functions',
        'flows': 'flow_flows',
    },
    'analytics': {
        'workspaces': 'analytics_workspaces',
    },
}

# All known apps and metadata types (for parsing)
KNOWN_APPS = set(PRODUCTS.keys())
ALL_META_TYPES = set()
for pmap in EXTRACTOR_MAP.values():
    ALL_META_TYPES.update(pmap.keys())

KNOWN_ACTIONS = {'save_curl', 'extract', 'analyze', 'setup', 'status'}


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
            base, product = get_base_client(d.name)
            if base in clients:
                ensure(base, product)
                if list(d.glob('*_field_analysis.html')):
                    clients[base][product]['output'] = True

    return clients


# =====================================================
# Client status display
# =====================================================

def show_client_table(clients):
    """Compact table: one row per client showing all products."""
    if not clients:
        print(f"\n  {RED}No clients found.{RESET}")
        print(f"  Run: {YELLOW}python help.py <client> save_curl crm{RESET}\n")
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

        # Report column (CRM + Recruit)
        reports = []
        if clients[base].get('crm', {}).get('output'):
            reports.append('CRM')
        if clients[base].get('recruit', {}).get('output'):
            reports.append('Recruit')
        if reports:
            parts.append(f"{GREEN}{'+'.join(reports)}{RESET}")
        else:
            parts.append(f"{DIM}--{RESET}")

        print(''.join(parts))

    # Legend
    print(f"\n  {DIM}CRM columns: modules/blueprints/workflows/functions")
    print(f"  Recruit: recruit_functions/recruit_modules/recruit_workflows/recruit_blueprints")
    print(f"  Flow: flow_functions/flow_flows")
    print(f"  Numbers = file count. {GREEN}N{RESET} = extracted. {RED}--{RESET} = missing.{RESET}")


def show_client_detail(clients):
    """Detailed per-client view with next-step commands."""
    if not clients:
        print(f"\n  {RED}No clients found.{RESET}")
        print(f"  Run: {YELLOW}python help.py <client> save_curl crm{RESET}\n")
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

            # Report status
            if pname in ('crm', 'recruit'):
                has_output = pdata.get('output', False) if pdata else False
                out_key = base if pname == 'crm' else f"{base}-recruit"
                print(f"      Report:                {CHECK if has_output else MISSING}  {DIM}output/{out_key}/{RESET}")

            # Next action (using new-style commands)
            if not has_config:
                print(f"\n      {YELLOW}Next -> python help.py {base} save_curl {pname}{RESET}")
            elif missing_dirs:
                print(f"\n      {YELLOW}Next -> python help.py {base} extract {pname} --all{RESET}")
            elif pname == 'crm' and not pdata.get('output', False):
                print(f"\n      {YELLOW}Next -> python help.py {base} analyze crm{RESET}")
            elif pname == 'recruit' and not pdata.get('output', False):
                print(f"\n      {DIM}Auto-generated when CRM analysis runs{RESET}")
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
                print(f"      {pname}: {YELLOW}python help.py {base} save_curl {pname}{RESET}  {DIM}(creds from {domain}){RESET}")

    print()


# =====================================================
# Help topics (static reference docs)
# =====================================================

def show_overview(root=None, clients=None):
    print(heading("ZOHO FIELD ANALYZER - COMMAND REFERENCE"))
    print(f"""
{BOLD}Three-step workflow:{RESET}

  {MAGENTA}1. SETUP{RESET}     Save credentials from browser DevTools
  {MAGENTA}2. EXTRACT{RESET}   Pull raw data from Zoho APIs
  {MAGENTA}3. ANALYZE{RESET}   Generate field analysis + HTML report

{BOLD}Targeted commands (4 dimensions):{RESET}

  {YELLOW}python help.py <client> <action> [app] [type...]{RESET}

  {DIM}Dimensions:
    Client = blades, lamont, etc.         (who)
    Action = save_curl, extract, analyze  (what)
    App    = crm (default), recruit, flow (where)
    Type   = modules, workflows, etc.     (which data)

  Not every action uses every dimension:
    save_curl  Client + App               creds cover the whole app
    extract    Client + App + Type        pick which metadata to pull
    analyze    Client + App               runs full analysis pipeline
    status     Client                     shows everything for a client{RESET}

{BOLD}Examples:{RESET}

  {YELLOW}python help.py blades save_curl recruit{RESET}           {DIM}# creds for all of Recruit{RESET}
  {YELLOW}python help.py blades extract recruit modules{RESET}     {DIM}# Extract Recruit modules{RESET}
  {YELLOW}python help.py blades extract recruit --all{RESET}       {DIM}# Extract all Recruit data{RESET}
  {YELLOW}python help.py blades extract crm functions{RESET}       {DIM}# Extract CRM functions{RESET}
  {YELLOW}python help.py blades extract functions{RESET}            {DIM}# Same (crm is default){RESET}
  {YELLOW}python help.py lamont analyze crm{RESET}                  {DIM}# Run CRM analysis{RESET}
  {YELLOW}python help.py blades status{RESET}                       {DIM}# Status for one client{RESET}

{BOLD}Reference docs:{RESET}

  {YELLOW}python help.py{RESET}             This overview + client summary
  {YELLOW}python help.py status{RESET}      Detailed status for all clients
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
        print(f"\n  {DIM}No clients found. Run 'python help.py <client> save_curl crm' to start.{RESET}")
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
  {BOLD}One set of credentials per app{RESET} — covers all metadata types in that app.

{example("CRM credentials", "python help.py acme save_curl crm")}
{example("Recruit credentials", "python help.py acme save_curl recruit")}
{example("Flow credentials", "python help.py acme save_curl flow")}

  {DIM}These generate:{RESET}
    python save_curl.py acme              {DIM}# CRM -> modules, workflows, blueprints, functions{RESET}
    python save_curl.py acme-recruit      {DIM}# Recruit -> modules, workflows, blueprints, functions{RESET}
    python save_curl.py acme-flow         {DIM}# Flow -> functions, flows{RESET}

  Credentials saved to: config/<client_key>.yaml
""")

    print(section("Step 3: Test connection"))
    print(f"""
{example("Test CRM", "python -m src.extractors.main --client acme --test")}
{example("Test Recruit", "python -m src.extractors.main --client acme-recruit --test")}
{example("Test Flow", "python -m src.extractors.main --client acme-flow --test")}
""")


def show_extract():
    print(heading("EXTRACT - Pull data from Zoho APIs"))

    print(section("CRM"))
    print(f"""
{example("All at once", "python help.py acme extract crm --all")}

{example("One at a time", "python help.py acme extract crm modules")}
{cmd("python help.py acme extract crm workflows")}
{cmd("python help.py acme extract crm blueprints")}
{cmd("python help.py acme extract crm functions")}

  {DIM}(App defaults to crm, so these are equivalent:){RESET}
{cmd("python help.py acme extract modules")}
{cmd("python help.py acme extract --all")}
""")

    print(section("Recruit"))
    print(f"""
{example("Save creds first", "python help.py acme save_curl recruit")}
{note("Copy as cURL from recruit.zoho.com DevTools")}

{example("Extract all", "python help.py acme extract recruit --all")}
{example("Just functions", "python help.py acme extract recruit functions")}
{example("Multiple types", "python help.py acme extract recruit modules workflows")}
""")

    print(section("Flow"))
    print(f"""
{example("Save creds first", "python help.py acme save_curl flow")}

{example("Extract all", "python help.py acme extract flow --all")}
{example("Just functions", "python help.py acme extract flow functions")}
""")

    print(section("Analytics"))
    print(f"""
{example("Save creds first", "python help.py acme save_curl analytics")}

{example("Extract workspaces", "python help.py acme extract analytics workspaces")}
""")

    print(section("Blueprint options"))
    print(f"""
  {DIM}Add --with-transitions to any blueprint extraction:{RESET}

{example("CRM blueprints", "python help.py acme extract crm blueprints --with-transitions")}
{example("Recruit blueprints, active only", "python help.py acme extract recruit blueprints --with-transitions --status active")}
""")

    print(section("Type reference by app"))
    print(f"""
  {BOLD}App        Available Types                    Creds From{RESET}
  {'-' * 70}
  crm        modules, workflows, blueprints,    crm.zoho.com
             functions
  recruit    modules, workflows, blueprints,    recruit.zoho.com
             functions
  flow       functions, flows                   flow.zoho.com
  analytics  workspaces                         analytics.zoho.com
""")


def show_analyze():
    print(heading("ANALYZE - Generate field analysis & reports"))

    print(section("Run analysis"))
    print(f"""
{example("CRM analysis (auto-discovers Recruit/Flow)", "python help.py acme analyze crm")}

  {DIM}Generates the underlying command:{RESET}
    python -m src.analyzers.main data/acme/raw output/acme Acme
""")

    print(section("Auto-discovery"))
    print(f"""
  The analyzer automatically finds sibling product data.
  {BOLD}No copying required.{RESET}

  Given: data/acme/raw
  Finds:
    data/acme-flow/raw/flow_functions/         {DIM}-> analyzed with CRM{RESET}
    data/acme-recruit/raw/                     {DIM}-> separate Recruit pipeline{RESET}

  {BOLD}CRM + Flow{RESET} share a report (Flow functions reference CRM fields).
  {BOLD}Recruit{RESET} gets its own independent report with its own fields.
""")

    print(section("Pipeline"))
    print(f"""
  {BOLD}CRM Pipeline:{RESET}
  Phase 1    Build Rosetta Stone        {DIM}CRM field name mapping{RESET}
  Phase 2    Register fields            {DIM}disabled/visible/referenced{RESET}
  Phase 3    Analyze blueprints         {DIM}entries, writes, evaluations{RESET}
  Phase 4    Analyze workflows          {DIM}criteria -> evaluations, updates -> writes{RESET}
  Phase 5    Analyze Deluge functions   {DIM}CRM + Flow (auto-discovered){RESET}
  Phase 6    Generate markdown/JSON     {DIM}per-module, per-field, AI export{RESET}
  Phase 7    Build HTML report          {DIM}output/<client>/<client>_field_analysis.html{RESET}

  {BOLD}Recruit Pipeline (auto-discovered, separate output):{RESET}
  Phase 1    Build Rosetta Stone        {DIM}recruit module field definitions{RESET}
  Phase 2    Register recruit fields    {DIM}separate tracker{RESET}
  Phase 3    Analyze recruit blueprints {DIM}status field entries, transitions{RESET}
  Phase 4    Analyze recruit workflows  {DIM}trigger fields, criteria, field updates{RESET}
  Phase 5    Analyze recruit functions  {DIM}Deluge reads, writes, evaluations{RESET}
  Phase 6    Generate markdown/JSON     {DIM}per-module, per-field, AI export{RESET}
  Phase 7    Build HTML report          {DIM}output/<client>-recruit/<client>_recruit_field_analysis.html{RESET}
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
    {DIM}Recruit BP: Phase 4 > Checks{RESET}         {DIM}(blue "recruit" badge){RESET}
    {DIM}Recruit WF: Update Status{RESET}             {DIM}(blue "recruit" badge){RESET}
    {DIM}Flow Function: Sync_Records{RESET}          {DIM}(gold "flow" badge){RESET}
""")

    print(section("Output files"))
    print(f"""
  {BOLD}output/<client>/{RESET}                        {DIM}CRM analysis{RESET}
    <client>_field_analysis.html   {DIM}Interactive CRM HTML report{RESET}
    field_analysis.json            {DIM}AI-readable export{RESET}
    rosetta_stone.json             {DIM}CRM field name mapping{RESET}
    analysis_summary.json          {DIM}Stats and metadata{RESET}
    INDEX.md                       {DIM}Module overview{RESET}
    *_synopsis.md                  {DIM}Per-module markdown{RESET}
    fields/                        {DIM}Per-field detail pages{RESET}

  {BOLD}output/<client>-recruit/{RESET}                {DIM}Recruit analysis (auto-generated){RESET}
    <client>_recruit_field_analysis.html   {DIM}Interactive Recruit HTML report{RESET}
    field_analysis.json            {DIM}AI-readable export{RESET}
    rosetta_stone.json             {DIM}Recruit field name mapping{RESET}
    analysis_summary.json          {DIM}Stats and metadata{RESET}
    INDEX.md                       {DIM}Module overview{RESET}
    *_synopsis.md                  {DIM}Per-module markdown{RESET}
    fields/                        {DIM}Per-field detail pages{RESET}
""")


def show_products():
    print(heading("MULTI-PRODUCT SETUP"))

    print(section("Supported Zoho products"))
    print(f"""
  {BOLD}Product    Suffix       Credentials From          Types{RESET}
  {'-' * 78}
  CRM        (none)       crm.zoho.com              modules, workflows, blueprints, functions
  Recruit    -recruit     recruit.zoho.com          modules, workflows, blueprints, functions
  Flow       -flow        flow.zoho.com             functions, flows
  Analytics  -analytics   analytics.zoho.com        workspaces
""")

    print(section("Complete workflow for a new client"))
    print(f"""
  Replace 'acme' with your client name.

  {BOLD}1. Save credentials:{RESET}
{cmd("python help.py acme save_curl crm")}
{cmd("python help.py acme save_curl recruit")}
{cmd("python help.py acme save_curl flow")}
{cmd("python help.py acme save_curl analytics")}

  {BOLD}2. Extract CRM:{RESET}
{cmd("python help.py acme extract crm --all")}

  {BOLD}3. Extract Recruit:{RESET}
{cmd("python help.py acme extract recruit --all")}

  {BOLD}4. Extract Flow:{RESET}
{cmd("python help.py acme extract flow --all")}

  {BOLD}5. Extract Analytics:{RESET}
{cmd("python help.py acme extract analytics --all")}

  {BOLD}6. Analyze (discovers everything automatically):{RESET}
{cmd("python help.py acme analyze crm")}

  {DIM}Produces two reports:{RESET}
    output/acme/acme_field_analysis.html             {DIM}CRM + Flow{RESET}
    output/acme-recruit/acme_recruit_field_analysis.html  {DIM}Recruit (auto-generated){RESET}
""")

    print(section("Adding a future Zoho product"))
    print(f"""
  To add Desk, Creator, etc.:

  1. Create extractor: src/extractors/desk/functions.py
  2. Add to PRODUCT_SOURCES in src/analyzers/main.py:
     {YELLOW}'desk': {{'suffix': 'desk', 'subdir': 'desk_functions', 'prefix': 'Desk Function'}},{RESET}
  3. Add to PRODUCTS + EXTRACTOR_MAP in help.py
  4. Save creds & extract:
{cmd("python help.py acme save_curl desk")}
{cmd("python help.py acme extract desk --all")}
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
        recruit_blueprints/          {DIM}.json blueprint configs{RESET}

    {BOLD}blades-flow/{RESET}                     {DIM}Flow{RESET}
      raw/
        flow_functions/              {DIM}.txt Deluge functions{RESET}
        flow_flows/                  {DIM}.json flow workflows{RESET}

  {BOLD}output/{RESET}
    {BOLD}blades/{RESET}                              {DIM}CRM report{RESET}
      blades_field_analysis.html     {DIM}Main CRM deliverable{RESET}
      field_analysis.json            {DIM}AI export{RESET}
      rosetta_stone.json             {DIM}Name mapping{RESET}
      analysis_summary.json          {DIM}Run stats{RESET}
      *_synopsis.md                  {DIM}Per-module md{RESET}
      fields/                        {DIM}Per-field md{RESET}

    {BOLD}blades-recruit/{RESET}                      {DIM}Recruit report (auto-generated){RESET}
      blades_recruit_field_analysis.html  {DIM}Recruit deliverable{RESET}
      field_analysis.json            {DIM}AI export{RESET}
      rosetta_stone.json             {DIM}Name mapping{RESET}
      analysis_summary.json          {DIM}Run stats{RESET}
      *_synopsis.md                  {DIM}Per-module md{RESET}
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
# Targeted command dispatch
# =====================================================

def _dir_status(root, ck, dirname):
    """Check a data directory and return (count, status_str)."""
    path = root / 'data' / ck / 'raw' / dirname
    if not path.exists():
        return -1, MISSING
    count = sum(1 for f in path.iterdir() if f.is_file())
    if count == 0:
        return 0, f"{RED}empty{RESET}"
    return count, f"{GREEN}{count} files{RESET}"


def do_save_curl(base, app, root):
    """Show save_curl command for a client + app."""
    ck = client_key(base, app)
    domain = PRODUCTS[app]['cred_domain']
    pmap = EXTRACTOR_MAP.get(app, {})
    covers = ', '.join(pmap.keys())

    print(f"\n  {BOLD}Save credentials: {base} / {app.upper()}{RESET}")
    print(f"  {DIM}Covers all {app.upper()} types: {covers}{RESET}")

    config_path = root / 'config' / f'{ck}.yaml'
    config_ok = config_path.exists()
    print(f"  Config:  {CHECK if config_ok else MISSING}  {DIM}config/{ck}.yaml{RESET}")

    print(f"\n  {BOLD}Command:{RESET}")
    print(f"  {YELLOW}python save_curl.py {ck}{RESET}")
    print(f"\n  {DIM}Capture cURL from {domain} -> DevTools -> Network -> Copy as cURL{RESET}")

    # Test command
    print(f"\n  {BOLD}Test connection:{RESET}")
    print(f"  {YELLOW}python -m src.extractors.main --client {ck} --test{RESET}")
    print()


def do_extract(base, app, meta_types, extra_flags, root):
    """Show extraction command for client + app + specific types."""
    ck = client_key(base, app)
    pmap = EXTRACTOR_MAP.get(app, {})

    if not pmap:
        print(f"  {RED}No extractors defined for '{app}'{RESET}")
        return

    # Resolve types
    if not meta_types or 'all' in meta_types:
        selected = list(pmap.keys())
    else:
        selected = []
        invalid = []
        for t in meta_types:
            if t in pmap:
                selected.append(t)
            else:
                invalid.append(t)
        if invalid:
            print(f"  {RED}Invalid type(s) for {app.upper()}: {', '.join(invalid)}{RESET}")
            avail = ', '.join(pmap.keys())
            print(f"  {DIM}Available: {avail}{RESET}")
            if not selected:
                return

    print(f"\n  {BOLD}Extract: {base} / {app.upper()} / {', '.join(selected)}{RESET}")

    # Config status
    config_path = root / 'config' / f'{ck}.yaml'
    config_ok = config_path.exists()
    print(f"  Config:  {CHECK if config_ok else MISSING}  {DIM}config/{ck}.yaml{RESET}")

    # Data dir status
    print()
    extractor_names = []
    for typ in selected:
        ename = pmap[typ]
        extractor_names.append(ename)
        count, status = _dir_status(root, ck, ename)
        print(f"  {ename + ':':<28} {status}")

    # Build command
    extract_list = ' '.join(extractor_names)
    flags = ' '.join(extra_flags) if extra_flags else ''
    cmd_str = f"python -m src.extractors.main --client {ck} --extract {extract_list}"
    if flags:
        cmd_str += f" {flags}"

    print(f"\n  {BOLD}Command:{RESET}")
    print(f"  {YELLOW}{cmd_str}{RESET}")

    if not config_ok:
        domain = PRODUCTS[app]['cred_domain']
        print(f"\n  {YELLOW}First, save credentials:{RESET}")
        print(f"  {YELLOW}python save_curl.py {ck}{RESET}  {DIM}(from {domain}){RESET}")

    print()


def do_analyze(base, app, root):
    """Show analysis command for a client."""
    if app == 'flow':
        print(f"\n  {DIM}Flow data is analyzed together with CRM. Run:{RESET}")
        print(f"  {YELLOW}python help.py {base} analyze crm{RESET}\n")
        return

    ck = client_key(base, app)
    display_name = base.title()

    print(f"\n  {BOLD}Analyze: {base} / {app.upper()}{RESET}")

    if app == 'crm':
        data_key = base
        out_key = base
    else:
        data_key = ck
        out_key = ck

    # Required data status
    required_dirs = EXTRACTOR_MAP.get(app, {})
    print(f"\n  {BOLD}Required data:{RESET}")
    all_ok = True
    for typ, dirname in required_dirs.items():
        count, status = _dir_status(root, data_key, dirname)
        print(f"    {dirname + ':':<28} {status}")
        if count <= 0:
            all_ok = False

    # Report status
    out_path = root / 'output' / out_key
    reports = list(out_path.glob('*_field_analysis.html')) if out_path.exists() else []
    if reports:
        report_name = reports[0].name
        print(f"\n  Report: {CHECK}  {DIM}output/{out_key}/{report_name}{RESET}")
    else:
        print(f"\n  Report: {MISSING}  {DIM}output/{out_key}/{RESET}")

    # Command
    if app == 'crm':
        print(f"\n  {BOLD}Command:{RESET}")
        print(f"  {YELLOW}python -m src.analyzers.main data/{data_key}/raw output/{out_key} {display_name}{RESET}")
        recruit_raw = root / 'data' / f'{base}-recruit' / 'raw'
        if recruit_raw.exists():
            print(f"  {DIM}(Recruit analysis will auto-run -> output/{base}-recruit/){RESET}")
    elif app == 'recruit':
        print(f"\n  {BOLD}Command:{RESET}")
        print(f"  {YELLOW}python -m src.analyzers.main data/{data_key}/raw output/{out_key} {display_name}-Recruit{RESET}")
        print(f"  {DIM}(Or just run CRM analysis — Recruit auto-discovers){RESET}")

    if not all_ok:
        print(f"\n  {YELLOW}Some data is missing. Run extraction first:{RESET}")
        print(f"  {YELLOW}python help.py {base} extract {app} --all{RESET}")

    print()


def do_client_status(base, root, clients=None):
    """Show status for a single client."""
    if clients is None:
        clients = scan_clients(root)

    if base not in clients:
        print(f"\n  {RED}Client '{base}' not found.{RESET}")
        if clients:
            print(f"  Known clients: {', '.join(sorted(clients.keys()))}")
        else:
            print(f"  No clients found. Run: {YELLOW}python help.py {base} save_curl crm{RESET}")
        print()
        return

    # Show just this client's detail
    single = {base: clients[base]}
    show_client_detail(single)


# =====================================================
# Argument parsing: the 4-dimension parser
# =====================================================

def parse_targeted_args(argv):
    """
    Parse: <client> <action> [app] [type...] [--flags]

    Returns a dict with keys:
      client:      str  (base name, no suffix)
      action:      str  (save_curl, extract, analyze, setup, status)
      app:         str  (crm, recruit, flow)
      types:       list (modules, workflows, etc.) or ['all']
      extra_flags: list (--with-transitions, --status active, etc.)

    Returns None if this doesn't look like a targeted command.
    """
    if not argv:
        return None

    args = list(argv)
    first = args[0].lower().strip('-')

    # If only one arg and it's a topic keyword, it's old topic mode
    topic_words = {'status', 'setup', 'extract', 'analyze', 'analysis',
                   'products', 'multi', 'data', 'dirs', 'all', 'help', 'h', '?'}
    if len(args) == 1 and first in topic_words:
        return None

    # If first arg is a known action with no further args, old topic mode
    if first in KNOWN_ACTIONS and len(args) == 1:
        return None

    # First arg must be the client name
    client_name = args[0].lower()
    base, detected_app = get_base_client(client_name)

    if len(args) < 2:
        return None

    action = args[1].lower()
    if action not in KNOWN_ACTIONS:
        return None

    # Parse remaining: [app] [types...] [--flags]
    rest = args[2:]
    app = None
    meta_types = []
    extra_flags = []

    i = 0
    while i < len(rest):
        token = rest[i]
        token_lower = token.lower()

        if token == '--all':
            meta_types = ['all']
            i += 1
        elif token.startswith('--'):
            # Pass through as extra flags (--with-transitions, --status active, etc.)
            extra_flags.append(token)
            # Check if next arg is a value for this flag
            if (i + 1 < len(rest)
                    and not rest[i + 1].startswith('--')
                    and rest[i + 1].lower() not in KNOWN_APPS
                    and rest[i + 1].lower() not in ALL_META_TYPES):
                extra_flags.append(rest[i + 1])
                i += 1
            i += 1
        elif token_lower in KNOWN_APPS and app is None:
            app = token_lower
            i += 1
        elif token_lower in ALL_META_TYPES:
            meta_types.append(token_lower)
            i += 1
        else:
            print(f"  {YELLOW}Warning: unrecognized argument '{token}'{RESET}")
            i += 1

    # Default app: if client was given as blades-recruit, use recruit; else crm
    if app is None:
        app = detected_app if detected_app != 'crm' else 'crm'

    return {
        'client': base,
        'action': action,
        'app': app,
        'types': meta_types,
        'extra_flags': extra_flags,
    }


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
    argv = sys.argv[1:]

    # ---- Mode 1: Try targeted 4-dimension parsing ----
    targeted = parse_targeted_args(argv)

    if targeted:
        action = targeted['action']
        base = targeted['client']
        app = targeted['app']
        types = targeted['types']
        extra = targeted['extra_flags']

        # Warn if types were given to an action that doesn't use them
        if action in ('save_curl', 'setup', 'analyze', 'status') and types:
            type_str = ', '.join(types)
            print(f"  {DIM}(Note: '{action}' operates on the whole app — "
                  f"ignoring type(s): {type_str}){RESET}")

        if action in ('save_curl', 'setup'):
            do_save_curl(base, app, root)
        elif action == 'extract':
            do_extract(base, app, types, extra, root)
        elif action == 'analyze':
            do_analyze(base, app, root)
        elif action == 'status':
            do_client_status(base, root)
        else:
            print(f"  {RED}Unknown action: {action}{RESET}")
            print(f"  Available: save_curl, extract, analyze, setup, status")

    # ---- Mode 2: Old topic-based help ----
    elif argv:
        clients = scan_clients(root)
        topic = argv[0].lower().strip('-')
        if topic in ('help', 'h', '?'):
            show_overview(root, clients)
        elif topic in TOPICS_STATIC:
            TOPICS_STATIC[topic]()
        elif topic in TOPICS_WITH_CONTEXT:
            TOPICS_WITH_CONTEXT[topic](root, clients)
        else:
            print(f"{RED}Unknown: '{argv[0]}' is not a topic or known client.{RESET}")
            all_topics = sorted(set(list(TOPICS_STATIC) + list(TOPICS_WITH_CONTEXT)))
            print(f"Topics: {', '.join(all_topics)}")
            print(f"\nOr targeted: python help.py <client> <action> [app] [type...]")
            sys.exit(1)

    # ---- Mode 3: No args -> overview ----
    else:
        clients = scan_clients(root)
        show_overview(root, clients)
