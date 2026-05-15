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
    python help.py snapshot            Snapshot commands (versioned raw copies)
    python help.py diff                Diff commands (compare snapshots)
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
      snapshot   = Client + App only        (auto-versions raw extraction)
      diff       = Client + App only        (compares snapshot vs current/snapshot)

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
        'dirs': ['modules', 'blueprints', 'workflows', 'functions', 'cadences_and_views', 'Schedules', 'assignment_rules', 'connections', 'templates'],
        'extract_cmd': 'modules workflows blueprints functions cadences schedules assignment_rules connections templates',
        'extract_flags': '',
        'cred_domain': 'crm.zoho.com',
    },
    'recruit': {
        'suffix': 'recruit',
        'dirs': ['modules', 'blueprints', 'workflows', 'functions'],
        'extract_cmd': 'modules blueprints workflows functions',
        'extract_flags': '',
        'cred_domain': 'recruit.zoho.com',
    },
    'flow': {
        'suffix': 'flow',
        'dirs': ['flows', 'functions', 'connections'],
        'extract_cmd': 'flows functions connections',
        'extract_flags': '',
        'cred_domain': 'flow.zoho.com',
    },
    'analytics': {
        'suffix': 'analytics',
        'dirs': ['workspaces'],
        'extract_cmd': 'workspaces',
        'extract_flags': '',
        'cred_domain': 'analytics.zoho.com',
    },
    'books': {
        'suffix': 'books',
        'dirs': ['workflows', 'functions'],
        'extract_cmd': 'workflows functions',
        'extract_flags': '',
        'cred_domain': 'books.zoho.com',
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
        'cadences': 'cadences',
        'schedules': 'schedules',
        'assignment_rules': 'assignment_rules',
        'connections': 'connections',
        'templates': 'templates',
    },
    'recruit': {
        'modules': 'modules',
        'workflows': 'workflows',
        'blueprints': 'blueprints',
        'functions': 'functions',
    },
    'flow': {
        'flows': 'flows',
        'functions': 'functions',
        'connections': 'connections',
    },
    'analytics': {
        'workspaces': 'workspaces',
    },
    'books': {
        'workflows': 'workflows',
        'functions': 'functions',
    },
}

# All known apps and metadata types (for parsing)
KNOWN_APPS = set(PRODUCTS.keys())
ALL_META_TYPES = set()
for pmap in EXTRACTOR_MAP.values():
    ALL_META_TYPES.update(pmap.keys())

KNOWN_ACTIONS = {'save_curl', 'extract', 'analyze', 'setup', 'status',
                 'snapshot', 'diff'}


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

    Supports both new layout (config/<client>/<app>.yaml, data/<client>/raw/<app>/)
    and legacy layout (config/<client-app>.yaml, data/<client-app>/raw/).

    Returns: {
        'blades': {
            'crm':     {'config': bool, 'dirs': {'modules': 15, ...}, 'output': bool},
            'recruit': {'config': bool, 'dirs': {'modules': 23}},
            ...
        }
    }
    """
    data_dir = root / 'data'
    config_dir = root / 'config'
    clients = {}

    def ensure(base, product):
        if base not in clients:
            clients[base] = {}
        if product not in clients[base]:
            clients[base][product] = {'config': False, 'dirs': {}, 'output': False}

    # Scan config/ — new layout: config/<client>/<app>.yaml
    if config_dir.is_dir():
        for client_dir in sorted(config_dir.iterdir()):
            if client_dir.is_dir():
                for yf in client_dir.glob('*.yaml'):
                    app = yf.stem
                    if app in KNOWN_APPS:
                        ensure(client_dir.name, app)
                        clients[client_dir.name][app]['config'] = True

        # Legacy: config/<client-app>.yaml
        for yf in sorted(config_dir.glob('*.yaml')):
            if yf.stem == 'client_template':
                continue
            if yf.parent == config_dir:  # top-level YAML only
                base, product = get_base_client(yf.stem)
                ensure(base, product)
                clients[base][product]['config'] = True

    # Scan data/ — new layout: data/<client>/raw/<app>/<subdir>/
    if data_dir.is_dir():
        for d in sorted(data_dir.iterdir()):
            if not d.is_dir():
                continue
            base, product = get_base_client(d.name)
            raw = d / 'raw'
            if raw.is_dir():
                # Check for new layout: raw/<app>/<subdir>/
                for app_name in KNOWN_APPS:
                    app_dir = raw / app_name
                    if app_dir.is_dir():
                        ensure(base, app_name)
                        for subdir in app_dir.iterdir():
                            if subdir.is_dir():
                                count = sum(1 for f in subdir.iterdir() if f.is_file())
                                clients[base][app_name]['dirs'][subdir.name] = count

                # Legacy layout: raw/<subdir>/ (no app level)
                for subdir in raw.iterdir():
                    if subdir.is_dir() and subdir.name not in KNOWN_APPS:
                        ensure(base, product)
                        count = sum(1 for f in subdir.iterdir() if f.is_file())
                        clients[base][product]['dirs'][subdir.name] = count

    # Scan for HTML reports — new layout: data/<client>/output/
    if data_dir.is_dir():
        for d in sorted(data_dir.iterdir()):
            if not d.is_dir():
                continue
            output = d / 'output'
            if output.is_dir():
                base = d.name
                # CRM report in output/
                if list(output.glob('*_field_analysis.html')):
                    ensure(base, 'crm')
                    clients[base]['crm']['output'] = True
                # Recruit report in output/recruit/
                recruit_out = output / 'recruit'
                if recruit_out.is_dir() and list(recruit_out.glob('*_field_analysis.html')):
                    ensure(base, 'recruit')
                    clients[base]['recruit']['output'] = True

    # Legacy: output/<client>/ and output/<client>-recruit/
    output_dir = root / 'output'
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
    print(f"\n  {DIM}CRM columns: modules/blueprints/workflows/functions/cadences/schedules/assignment_rules/connections/templates")
    print(f"  Recruit: modules/blueprints/workflows/functions")
    print(f"  Flow: flows/functions/connections")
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
            print(f"\n    {BOLD}{label}{RESET}")

            # Config
            print(f"      Config:  {CHECK if has_config else MISSING}  {DIM}config/{base}/{pname}.yaml{RESET}")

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
                out_path = f"data/{base}/output/" if pname == 'crm' else f"data/{base}/output/recruit/"
                print(f"      Report:                {CHECK if has_output else MISSING}  {DIM}{out_path}{RESET}")

            # Next action
            if not has_config:
                print(f"\n      {YELLOW}Next -> python save_curl.py {base}{RESET}  {DIM}(paste {pname} cURL){RESET}")
            elif missing_dirs:
                print(f"\n      {YELLOW}Next -> python extract.py --client {base} --app {pname} --meta all{RESET}")
            elif pname == 'crm' and not pdata.get('output', False):
                print(f"\n      {YELLOW}Next -> python analyze.py --client {base} --app crm{RESET}")
            elif pname == 'recruit' and not pdata.get('output', False):
                print(f"\n      {YELLOW}Next -> python analyze.py --client {base} --app recruit{RESET}")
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
                print(f"      {pname}: {YELLOW}python save_curl.py {base}{RESET}  {DIM}(paste cURL from {domain}){RESET}")

    print()


# =====================================================
# Help topics (static reference docs)
# =====================================================

def show_overview(root=None, clients=None):
    print(heading("ZOHO FIELD ANALYZER - COMMAND REFERENCE"))
    print(f"""
{BOLD}Core workflow:{RESET}

  {MAGENTA}1. SETUP{RESET}     Save credentials from browser DevTools
  {MAGENTA}2. EXTRACT{RESET}   Pull raw data from Zoho APIs
  {MAGENTA}3. ANALYZE{RESET}   Generate field analysis + HTML report

{BOLD}Change tracking (work in progress):{RESET}

  {MAGENTA}4. SNAPSHOT{RESET}  Versioned copy of an extraction (proof-of-work baseline)
  {MAGENTA}5. DIFF{RESET}      Compare snapshot vs current (or two snapshots)

{BOLD}Targeted commands (4 dimensions):{RESET}

  {YELLOW}python help.py <client> <action> [app] [type...]{RESET}

  {DIM}Dimensions:
    Client = blades, lamont, etc.                   (who)
    Action = save_curl, extract, analyze,           (what)
             snapshot, diff
    App    = crm (default), recruit, flow           (where)
    Type   = modules, workflows, etc.               (which data)

  Not every action uses every dimension:
    save_curl  Client + App               creds cover the whole app
    extract    Client + App + Type        pick which metadata to pull
    analyze    Client + App               runs full analysis pipeline
    snapshot   Client + App               versioned copy of raw extraction
    diff       Client + App               compare snapshot vs current
    status     Client                     shows everything for a client{RESET}

{BOLD}Examples:{RESET}

  {YELLOW}python help.py blades save_curl recruit{RESET}           {DIM}# creds for all of Recruit{RESET}
  {YELLOW}python help.py blades extract recruit modules{RESET}     {DIM}# Extract Recruit modules{RESET}
  {YELLOW}python help.py blades extract recruit --all{RESET}       {DIM}# Extract all Recruit data{RESET}
  {YELLOW}python help.py blades extract crm functions{RESET}       {DIM}# Extract CRM functions{RESET}
  {YELLOW}python help.py blades extract functions{RESET}            {DIM}# Same (crm is default){RESET}
  {YELLOW}python help.py lamont analyze crm{RESET}                  {DIM}# Run CRM analysis{RESET}
  {YELLOW}python snapshot.py --client blades --app crm{RESET}       {DIM}# Snapshot a baseline{RESET}
  {YELLOW}python diff.py --client blades --app crm{RESET}           {DIM}# Diff latest snapshot vs current{RESET}
  {YELLOW}python help.py blades status{RESET}                       {DIM}# Status for one client{RESET}

{BOLD}Reference docs:{RESET}

  {YELLOW}python help.py{RESET}             This overview + client summary
  {YELLOW}python help.py status{RESET}      Detailed status for all clients
  {YELLOW}python help.py setup{RESET}       Credential setup & configuration
  {YELLOW}python help.py extract{RESET}     All extraction commands
  {YELLOW}python help.py analyze{RESET}     Analysis pipeline & output files
  {YELLOW}python help.py snapshot{RESET}    Versioned raw extractions (baselines)
  {YELLOW}python help.py diff{RESET}        Compare snapshots / snapshot vs current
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
  For each Zoho product, open it in Chrome -> DevTools -> Network tab.
  Navigate to a page that triggers a {BOLD}REST API{RESET} request (returns JSON, not HTML).
  Find the request (status 200), right-click -> Copy as cURL (bash).

  {BOLD}Recommended endpoints to capture from:{RESET}

  {BOLD}CRM:{RESET}        Settings -> Developer Space -> Functions
              {DIM}Look for: crm.zoho.com/crm/v.../settings/functions{RESET}

  {BOLD}Recruit:{RESET}    Settings -> Developer Space -> Functions
              {DIM}Look for: recruit.zoho.com/recruit/v2/settings/functions{RESET}

  {BOLD}Flow:{RESET}       Any flow list or detail page
              {DIM}Look for: flow.zoho.com/rest/flows/ or /rest/flow-deluge-functions/{RESET}

  {BOLD}Books:{RESET}      Settings -> Automation -> Workflow Rules
              {DIM}Look for: books.zoho.com/api/v3/settings/workflows?...organization_id=...{RESET}

  {BOLD}Analytics:{RESET}  Open any workspace/dashboard
              {DIM}Look for: analytics.zoho.com/reportsapi/{RESET}

  {YELLOW}Important:{RESET} Avoid .do endpoints (e.g. CustomModule.do) — these are HTML
  pages with different auth. You need REST API calls that return JSON
  and include the x-zcsrf-token header.
""")

    print(section("Step 2: Save credentials"))
    print(f"""
  {BOLD}One set of credentials per app{RESET} — covers all metadata types in that app.

{example("CRM credentials", "python help.py acme save_curl crm")}
{example("Recruit credentials", "python help.py acme save_curl recruit")}
{example("Flow credentials", "python help.py acme save_curl flow")}

  {DIM}These generate:{RESET}
    python save_curl.py acme              {DIM}# paste cURL, app auto-detected from URL{RESET}

  Credentials saved to: config/<client>/<app>.yaml
""")

    print(section("Step 3: Test connection"))
    print(f"""
{example("Test CRM", "python extract.py --client acme --app crm --meta modules")}
{example("Test Recruit", "python extract.py --client acme --app recruit --meta functions")}
{example("Test Flow", "python extract.py --client acme --app flow --meta connections")}
""")


def show_extract():
    print(heading("EXTRACT - Pull data from Zoho APIs"))

    print(section("CRM"))
    print(f"""
{example("All at once", "python extract.py --client acme --app crm --meta all")}

{example("One at a time", "python extract.py --client acme --app crm --meta modules")}
{cmd("python extract.py --client acme --app crm --meta workflows")}
{cmd("python extract.py --client acme --app crm --meta blueprints")}
{cmd("python extract.py --client acme --app crm --meta functions")}
""")

    print(section("Recruit"))
    print(f"""
{example("Save creds first", "python save_curl.py acme")}
{note("Paste cURL from recruit.zoho.com — app auto-detected")}

{example("Extract all", "python extract.py --client acme --app recruit --meta all")}
{example("Just functions", "python extract.py --client acme --app recruit --meta functions")}
{example("Multiple types", "python extract.py --client acme --app recruit --meta modules workflows")}
""")

    print(section("Flow"))
    print(f"""
{example("Save creds first", "python save_curl.py acme")}

{example("Extract all", "python extract.py --client acme --app flow --meta all")}
{example("Just connections", "python extract.py --client acme --app flow --meta connections")}
""")

    print(section("Analytics"))
    print(f"""
{example("Save creds first", "python save_curl.py acme")}

{example("Extract workspaces", "python extract.py --client acme --app analytics --meta workspaces")}
""")

    print(section("Blueprint options"))
    print(f"""
  {DIM}Add --with-transitions to any blueprint extraction:{RESET}

{example("CRM blueprints", "python extract.py --client acme --app crm --meta blueprints --with-transitions")}
{example("Recruit blueprints, active only", "python extract.py --client acme --app recruit --meta blueprints --with-transitions --status active")}
""")

    print(section("Type reference by app"))
    print(f"""
  {BOLD}App        Available Types                    Creds From{RESET}
  {'-' * 70}
  crm        modules, workflows, blueprints,    crm.zoho.com
             functions, cadences, schedules,
             assignment_rules, connections,
             templates
  recruit    modules, workflows, blueprints,    recruit.zoho.com
             functions
  flow       flows, functions, connections       flow.zoho.com
  analytics  workspaces                         analytics.zoho.com
  books      workflows, functions                books.zoho.com
""")


def show_analyze():
    print(heading("ANALYZE - Generate field analysis & reports"))

    print(section("Run analysis"))
    print(f"""
{example("CRM analysis (auto-discovers Recruit/Flow)", "python analyze.py --client acme --app crm")}
{example("Recruit only", "python analyze.py --client acme --app recruit")}
{example("All apps", "python analyze.py --client acme --app all")}
""")

    print(section("Auto-discovery"))
    print(f"""
  The analyzer automatically finds sibling product data.
  {BOLD}No copying required.{RESET}

  Given: data/acme/raw/crm/
  Finds:
    data/acme/raw/flow/functions/         {DIM}-> analyzed with CRM{RESET}
    data/acme/raw/recruit/               {DIM}-> separate Recruit pipeline{RESET}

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
  Phase 7    Build HTML report          {DIM}data/<client>/output/<client>_field_analysis.html{RESET}

  {BOLD}Recruit Pipeline (auto-discovered, separate output):{RESET}
  Phase 1    Build Rosetta Stone        {DIM}recruit module field definitions{RESET}
  Phase 2    Register recruit fields    {DIM}separate tracker{RESET}
  Phase 3    Analyze recruit blueprints {DIM}status field entries, transitions{RESET}
  Phase 4    Analyze recruit workflows  {DIM}trigger fields, criteria, field updates{RESET}
  Phase 5    Analyze recruit functions  {DIM}Deluge reads, writes, evaluations{RESET}
  Phase 6    Generate markdown/JSON     {DIM}per-module, per-field, AI export{RESET}
  Phase 7    Build HTML report          {DIM}data/<client>/output/recruit/<client>_recruit_field_analysis.html{RESET}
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
  {BOLD}data/<client>/output/{RESET}                   {DIM}CRM analysis{RESET}
    <client>_field_analysis.html   {DIM}Interactive CRM HTML report{RESET}
    field_analysis.json            {DIM}AI-readable export{RESET}
    rosetta_stone.json             {DIM}CRM field name mapping{RESET}
    analysis_summary.json          {DIM}Stats and metadata{RESET}
    INDEX.md                       {DIM}Module overview{RESET}
    *_synopsis.md                  {DIM}Per-module markdown{RESET}
    fields/                        {DIM}Per-field detail pages{RESET}

  {BOLD}data/<client>/output/recruit/{RESET}            {DIM}Recruit analysis{RESET}
    <client>_recruit_field_analysis.html   {DIM}Interactive Recruit HTML report{RESET}
    field_analysis.json            {DIM}AI-readable export{RESET}
    rosetta_stone.json             {DIM}Recruit field name mapping{RESET}
    analysis_summary.json          {DIM}Stats and metadata{RESET}
    INDEX.md                       {DIM}Module overview{RESET}
    *_synopsis.md                  {DIM}Per-module markdown{RESET}
    fields/                        {DIM}Per-field detail pages{RESET}
""")


def show_snapshot():
    print(heading("SNAPSHOT - Versioned copies of raw extractions"))

    print(section("What it does"))
    print(f"""
  Copies the current {BOLD}data/<client>/raw/<app>/{RESET} into a versioned snapshot
  under {BOLD}data/<client>/snapshots/v<N>/<app>/{RESET}.

  Each app has its own counter (CRM v1, v2, v3 ... independent of Flow's).
  Use these snapshots later as a 'before' baseline for diff comparisons.
""")

    print(section("Commands"))
    print(f"""
{example("Snapshot one app (auto-versioned)", "python snapshot.py --client acme --app crm")}
{example("Snapshot every app present", "python snapshot.py --client acme --app all")}
{example("Snapshot with a label", "python snapshot.py --client acme --app crm --label baseline")}
{example("List existing snapshots", "python snapshot.py --client acme --list")}
""")

    print(section("Output layout"))
    print(f"""
  {BOLD}data/<client>/snapshots/v<N>/<app>/{RESET}      {DIM}Full copy of raw/<app>{RESET}
  {BOLD}data/<client>/snapshots/manifest.yaml{RESET}    {DIM}Metadata + last-per-app pointer{RESET}

  The {BOLD}*{RESET} marker in --list output marks the most-recent snapshot per app.
  That's the default 'from' side when running diff.
""")

    print(section("Typical workflow"))
    print(f"""
  1. {cmd("python extract.py --client acme --app crm --meta all")}
  2. {cmd("python snapshot.py --client acme --app crm --label before-cleanup")}
  3. (do work in Zoho)
  4. {cmd("python extract.py --client acme --app crm --meta all")}
  5. {cmd("python diff.py --client acme --app crm")}     {DIM}# compares v1 vs current{RESET}
""")


def show_diff():
    print(heading("DIFF - Compare snapshots and report changes"))

    print(section("Prerequisite: take a snapshot first"))
    print(f"""
  Diff compares against {BOLD}snapshots{RESET}, so you need at least one before you
  can run a meaningful diff. The typical sequence is:

  1. {YELLOW}python extract.py --client acme --app crm --meta all{RESET}     {DIM}# initial pull{RESET}
  2. {YELLOW}python snapshot.py --client acme --app crm --label baseline{RESET}  {DIM}# freeze it{RESET}
  3. (do work in Zoho){RESET}
  4. {YELLOW}python extract.py --client acme --app crm --meta all{RESET}     {DIM}# re-pull{RESET}
  5. {YELLOW}python diff.py --client acme --app crm{RESET}                   {DIM}# v1 vs current{RESET}

  See {YELLOW}python help.py snapshot{RESET} for how snapshots are versioned and stored.
""")

    print(section("What it does"))
    print(f"""
  Compares two extraction trees (snapshot vs current, or two snapshots)
  and produces:

  {BOLD}diff.html{RESET}    Interactive viewer (filter by change type / category, search;
                click a file to see unified or side-by-side diff)
  {BOLD}diff.md{RESET}      Clean markdown summary - paste into client emails / docs
  {BOLD}audit.csv{RESET}    Audit-trail-only changes ({DIM}modified_by, last_modified_by{RESET})
                captured separately so structural changes stay uncluttered

  Volatile fields ({DIM}modified_time, last_execution_time, last_executed_time, etc.{RESET})
  are stripped before comparison so re-extracting unchanged data shows zero
  differences.
""")

    print(section("Commands"))
    print(f"""
{example("Latest snapshot vs current (default)", "python diff.py --client acme --app crm")}
{example("Specific snapshot vs current", "python diff.py --client acme --app crm --from v1")}
{example("Two snapshots", "python diff.py --client acme --app crm --from v1 --to v2")}
{example("Diff every app with snapshots", "python diff.py --client acme --app all")}
""")

    print(section("Output layout"))
    print(f"""
  {BOLD}data/<client>/diffs/<app>_<from>-vs-<to>_<timestamp>/{RESET}
    diff.html
    diff.md
    audit.csv

  Each run creates a new timestamped folder so prior reports are preserved.
""")

    print(section("Side labels"))
    print(f"""
  {BOLD}vN{RESET}         A specific snapshot version (e.g. v1, v2)
  {BOLD}latest{RESET}     The most recent snapshot for that app (default --from)
  {BOLD}current{RESET}    The current data/<client>/raw/<app>/ extraction (default --to)
""")


def show_products():
    print(heading("MULTI-PRODUCT SETUP"))

    print(section("Supported Zoho products"))
    print(f"""
  {BOLD}Product    App Key      Credentials From          Types{RESET}
  {'-' * 78}
  CRM        crm          crm.zoho.com              modules, workflows, blueprints, functions,
                                                    cadences, schedules, assignment_rules,
                                                    connections, templates
  Recruit    recruit      recruit.zoho.com          modules, workflows, blueprints, functions
  Flow       flow         flow.zoho.com             flows, functions, connections
  Analytics  analytics    analytics.zoho.com        workspaces
  Books      books        books.zoho.com            workflows
""")

    print(section("Complete workflow for a new client"))
    print(f"""
  Replace 'acme' with your client name.

  {BOLD}1. Save credentials (one per app, auto-detected):{RESET}
{cmd("python save_curl.py acme")}      {DIM}# paste CRM cURL{RESET}
{cmd("python save_curl.py acme")}      {DIM}# paste Recruit cURL{RESET}
{cmd("python save_curl.py acme")}      {DIM}# paste Flow cURL{RESET}
{cmd("python save_curl.py acme")}      {DIM}# paste Analytics cURL{RESET}

  {BOLD}2. Extract CRM:{RESET}
{cmd("python extract.py --client acme --app crm --meta all")}

  {BOLD}3. Extract Recruit:{RESET}
{cmd("python extract.py --client acme --app recruit --meta all")}

  {BOLD}4. Extract Flow:{RESET}
{cmd("python extract.py --client acme --app flow --meta all")}

  {BOLD}5. Extract Analytics:{RESET}
{cmd("python extract.py --client acme --app analytics --meta all")}

  {BOLD}6. Analyze (discovers everything automatically):{RESET}
{cmd("python analyze.py --client acme --app all")}

  {DIM}Produces two reports:{RESET}
    data/acme/output/acme_field_analysis.html              {DIM}CRM + Flow{RESET}
    data/acme/output/recruit/acme_recruit_field_analysis.html  {DIM}Recruit{RESET}
""")

    print(section("Adding a future Zoho product"))
    print(f"""
  To add Desk, Creator, etc.:

  1. Create extractor: src/extractors/desk/functions.py
  2. Add to APP_REGISTRY in extract.py
  3. Add to PRODUCT_SOURCES in src/analyzers/main.py:
     {YELLOW}'desk': {{'app': 'desk', 'subdir': 'functions', 'prefix': 'Desk Function'}},{RESET}
  4. Add to PRODUCTS + EXTRACTOR_MAP in help.py
  5. Save creds & extract:
{cmd("python save_curl.py acme")}   {DIM}# paste desk cURL{RESET}
{cmd("python extract.py --client acme --app desk --meta all")}
  6. Re-run analysis (auto-discovers the new product)
""")


def show_data():
    print(heading("DATA DIRECTORY STRUCTURE"))
    print(f"""
  {BOLD}All data under one client root:{RESET}

  {BOLD}config/{RESET}
    {BOLD}blades/{RESET}                          {DIM}One YAML per app{RESET}
      crm.yaml                       {DIM}CRM credentials{RESET}
      recruit.yaml                   {DIM}Recruit credentials{RESET}
      flow.yaml                      {DIM}Flow credentials{RESET}
      analytics.yaml                 {DIM}Analytics credentials{RESET}

  {BOLD}data/{RESET}
    {BOLD}blades/{RESET}
      raw/
        {BOLD}crm/{RESET}                         {DIM}CRM extraction{RESET}
          modules/                   {DIM}.json{RESET}
          blueprints/                {DIM}.json{RESET}
          workflows/                 {DIM}.json{RESET}
          functions/                 {DIM}.txt{RESET}

        {BOLD}recruit/{RESET}                     {DIM}Recruit extraction{RESET}
          modules/                   {DIM}.json module field configs{RESET}
          blueprints/                {DIM}.json blueprint configs{RESET}
          workflows/                 {DIM}.json workflow rules{RESET}
          functions/                 {DIM}.txt Deluge functions{RESET}

        {BOLD}flow/{RESET}                        {DIM}Flow extraction{RESET}
          flows/                     {DIM}.json flow workflows{RESET}
          functions/                 {DIM}.txt Deluge functions{RESET}
          connections/               {DIM}.json connector configs{RESET}

        {BOLD}analytics/{RESET}                   {DIM}Analytics extraction{RESET}
          workspaces/                {DIM}.json workspace configs{RESET}

      {BOLD}output/{RESET}                          {DIM}Analysis results{RESET}
        blades_field_analysis.html   {DIM}CRM HTML report{RESET}
        field_analysis.json          {DIM}AI export{RESET}
        rosetta_stone.json           {DIM}Name mapping{RESET}
        analysis_summary.json        {DIM}Run stats{RESET}
        *_synopsis.md                {DIM}Per-module md{RESET}
        fields/                      {DIM}Per-field md{RESET}

        {BOLD}recruit/{RESET}                     {DIM}Recruit analysis{RESET}
          blades_recruit_field_analysis.html  {DIM}Recruit HTML report{RESET}
          field_analysis.json        {DIM}AI export{RESET}
          rosetta_stone.json         {DIM}Name mapping{RESET}
""")


def show_all(root, clients):
    show_overview(root, clients)
    show_status(root, clients)
    show_setup()
    show_extract()
    show_analyze()
    show_snapshot()
    show_diff()
    show_products()
    show_data()


# =====================================================
# Targeted command dispatch
# =====================================================

def _dir_status(root, base, app, dirname):
    """Check a data directory and return (count, status_str).

    Tries new layout (data/<base>/raw/<app>/<dirname>) then legacy.
    """
    # New layout
    path = root / 'data' / base / 'raw' / app / dirname
    if path.exists():
        count = sum(1 for f in path.iterdir() if f.is_file())
        if count == 0:
            return 0, f"{RED}empty{RESET}"
        return count, f"{GREEN}{count} files{RESET}"

    # Legacy layout
    ck = client_key(base, app)
    legacy = root / 'data' / ck / 'raw' / dirname
    if legacy.exists():
        count = sum(1 for f in legacy.iterdir() if f.is_file())
        if count == 0:
            return 0, f"{RED}empty{RESET}"
        return count, f"{GREEN}{count} files{RESET}"

    return -1, MISSING


def do_save_curl(base, app, root):
    """Show save_curl command for a client + app."""
    domain = PRODUCTS[app]['cred_domain']
    pmap = EXTRACTOR_MAP.get(app, {})
    covers = ', '.join(pmap.keys())

    print(f"\n  {BOLD}Save credentials: {base} / {app.upper()}{RESET}")
    print(f"  {DIM}Covers all {app.upper()} types: {covers}{RESET}")

    config_path = root / 'config' / base / f'{app}.yaml'
    config_ok = config_path.exists()
    print(f"  Config:  {CHECK if config_ok else MISSING}  {DIM}config/{base}/{app}.yaml{RESET}")

    print(f"\n  {BOLD}Command:{RESET}")
    print(f"  {YELLOW}python save_curl.py {base}{RESET}")
    print(f"\n  {DIM}Capture cURL from {domain} -> DevTools -> Network -> Copy as cURL{RESET}")
    print(f"  {DIM}App is auto-detected from URL domain{RESET}")

    # Test command
    print(f"\n  {BOLD}Test connection:{RESET}")
    print(f"  {YELLOW}python extract.py --client {base} --app {app} --meta {list(pmap.keys())[0]}{RESET}")
    print()


def do_extract(base, app, meta_types, extra_flags, root):
    """Show extraction command for client + app + specific types."""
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
    config_path = root / 'config' / base / f'{app}.yaml'
    config_ok = config_path.exists()
    print(f"  Config:  {CHECK if config_ok else MISSING}  {DIM}config/{base}/{app}.yaml{RESET}")

    # Data dir status
    print()
    for typ in selected:
        ename = pmap[typ]
        count, status = _dir_status(root, base, app, ename)
        print(f"  {ename + ':':<28} {status}")

    # Build command
    meta_list = ' '.join(selected) if selected != list(pmap.keys()) else 'all'
    flags = ' '.join(extra_flags) if extra_flags else ''
    cmd_str = f"python extract.py --client {base} --app {app} --meta {meta_list}"
    if flags:
        cmd_str += f" {flags}"

    print(f"\n  {BOLD}Command:{RESET}")
    print(f"  {YELLOW}{cmd_str}{RESET}")

    if not config_ok:
        domain = PRODUCTS[app]['cred_domain']
        print(f"\n  {YELLOW}First, save credentials:{RESET}")
        print(f"  {YELLOW}python save_curl.py {base}{RESET}  {DIM}(from {domain}){RESET}")

    print()


def do_analyze(base, app, root):
    """Show analysis command for a client."""
    if app == 'flow':
        print(f"\n  {DIM}Flow data is analyzed together with CRM. Run:{RESET}")
        print(f"  {YELLOW}python help.py {base} analyze crm{RESET}\n")
        return

    print(f"\n  {BOLD}Analyze: {base} / {app.upper()}{RESET}")

    # Required data status
    required_dirs = EXTRACTOR_MAP.get(app, {})
    print(f"\n  {BOLD}Required data:{RESET}")
    all_ok = True
    for typ, dirname in required_dirs.items():
        count, status = _dir_status(root, base, app, dirname)
        print(f"    {dirname + ':':<28} {status}")
        if count <= 0:
            all_ok = False

    # Report status — check new layout then legacy
    out_path = root / 'data' / base / 'output'
    if app == 'recruit':
        out_path = out_path / 'recruit'
    reports = list(out_path.glob('*_field_analysis.html')) if out_path.exists() else []
    if reports:
        report_name = reports[0].name
        rel_path = out_path.relative_to(root)
        print(f"\n  Report: {CHECK}  {DIM}{rel_path}/{report_name}{RESET}")
    else:
        print(f"\n  Report: {MISSING}")

    # Command
    print(f"\n  {BOLD}Command:{RESET}")
    print(f"  {YELLOW}python analyze.py --client {base} --app {app}{RESET}")
    if app == 'crm':
        print(f"  {DIM}(Recruit auto-discovered if data exists){RESET}")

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
    'snapshot': show_snapshot,
    'snapshots': show_snapshot,
    'diff': show_diff,
    'diffs': show_diff,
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
