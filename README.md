# Zoho Field Analyzer

A comprehensive tool for extracting and analyzing Zoho metadata across multiple products (CRM, Recruit, Flow) to understand how and where field values are transformed across your configuration.

## Project Goals

### Phase 1: Data Extraction
Extract metadata from multiple Zoho products:

**Zoho CRM:**
- Deluge Functions (standalone scripts)
- Workflows (field updates, tasks, notifications)
- Blueprints (transition logic)
- Modules (field definitions, layouts)

**Zoho Recruit:**
- Deluge Functions (recruit-specific automation)
- Modules (field configurations via HTML parsing)
- Workflow Rules (triggers, conditions, actions via HTML parsing)
- Blueprints (process flows, transitions, field updates via HTML/JSON parsing)

**Zoho Flow:**
- Deluge Functions (flow automation scripts)
- Flow Workflows (integration flows)

### Phase 2: Field Mapping Analysis
Create a comprehensive "Rosetta Stone" that maps:
- Every field in your CRM
- All locations where each field is read or modified
- The transformation logic applied
- Dependencies between fields
- Workflow chains that affect fields

## Project Structure

```
zoho-field-analyzer/
├── src/
│   ├── extractors/               # Data extraction
│   │   ├── main.py              # Extraction orchestrator
│   │   ├── base.py              # Base extractor class
│   │   ├── functions.py         # CRM Deluge functions
│   │   ├── workflows.py         # CRM workflows
│   │   ├── blueprints.py        # CRM blueprints
│   │   ├── modules.py           # CRM module metadata
│   │   ├── recruit/             # Zoho Recruit extractors
│   │   │   ├── functions.py     # Recruit Deluge functions
│   │   │   ├── modules.py       # Recruit module configs (HTML)
│   │   │   ├── workflows.py     # Recruit workflow rules (HTML)
│   │   │   └── blueprints.py    # Recruit blueprints (JSON)
│   │   └── flow/                # Zoho Flow extractors
│   │       ├── functions.py     # Flow Deluge functions
│   │       └── flows.py         # Flow workflows
│   ├── analyzers/               # Analysis pipeline
│   │   ├── main.py              # Analysis orchestrator
│   │   ├── rosetta.py           # Field mapping builder
│   │   ├── blueprint_analyzer.py
│   │   ├── workflow_analyzer.py
│   │   ├── deluge_analyzer.py
│   │   └── html_builder.py      # HTML report generator
│   ├── api/
│   │   └── zoho_client.py       # HTTP client (curl.exe wrapper)
│   └── utils/
│       ├── file_helpers.py
│       └── logging_config.py
├── config/                       # Credentials (plain text files)
│   ├── {client}/                # CRM credentials
│   │   ├── cookie.txt
│   │   ├── csrf_token.txt
│   │   └── org_id.txt
│   ├── {client}-recruit/        # Recruit credentials
│   └── {client}-flow/           # Flow credentials
├── data/                         # Extracted data
│   ├── {client}/raw/            # CRM data
│   │   ├── modules/
│   │   ├── blueprints/
│   │   ├── workflows/
│   │   └── functions/
│   ├── {client}-recruit/raw/    # Recruit data
│   │   ├── recruit_functions/
│   │   ├── recruit_modules/
│   │   ├── recruit_workflows/
│   │   └── recruit_blueprints/
│   └── {client}-flow/raw/       # Flow data
│       ├── flow_functions/
│       └── flow_flows/
├── output/                       # Analysis results
│   └── {client}/
│       ├── {client}_field_analysis.html  # Main deliverable
│       ├── field_analysis.json           # AI-readable export
│       └── rosetta_stone.json
├── save_curl.py                  # Credential capture tool
├── help.py                       # Context-aware help system
└── requirements.txt
```

## Quick Start

### 1. Installation

```bash
pip install -r requirements.txt
```

### 2. Capture Credentials

For each Zoho product you want to extract from:

```bash
# Open the product in Chrome DevTools
# Copy a network request as cURL (any successful request)
# Paste into curl.txt

# Save CRM credentials
python save_curl.py acme

# Save Recruit credentials (optional)
python save_curl.py acme-recruit

# Save Flow credentials (optional)
python save_curl.py acme-flow
```

This creates credential files in `config/{client}/` directories.

### 3. Extract Data

```bash
# Extract CRM data (required for analysis)
python -m src.extractors.main --client acme --extract modules workflows blueprints functions

# Extract Recruit data (optional)
python -m src.extractors.main --client acme-recruit --extract recruit_functions recruit_modules recruit_workflows recruit_blueprints

# Extract Flow data (optional)
python -m src.extractors.main --client acme-flow --extract flow_functions flow_flows
```

### 4. Analyze Data

```bash
# Generate comprehensive field analysis HTML report
# Automatically discovers and includes Recruit/Flow data
python -m src.analyzers.main data/acme/raw output/acme Acme
```

The analyzer automatically finds sibling product data (e.g., `data/acme-recruit/raw`) and includes it in the analysis with appropriate badges ("Recruit Function", "Flow Function").

## Getting Zoho Credentials

Zoho uses browser-based authentication. The `save_curl.py` script automates credential extraction:

### For CRM, Recruit, or Flow:

1. **Open Chrome DevTools** (F12) → Network tab
2. **Navigate to the product:**
   - CRM: `crm.zoho.com`
   - Recruit: `recruit.zoho.com` → Setup → Modules → Page Layout (for recruit_modules)
   - Flow: `flow.zoho.com`
3. **Find a successful request** (200 status)
4. **Right-click → Copy → Copy as cURL**
5. **Paste into `curl.txt`** in project root
6. **Run:** `python save_curl.py <client-name>`

The script automatically:
- Tests the credentials
- Extracts cookie, CSRF token, org ID, and all headers
- Saves to `config/{client-name}/` directory

### Important Notes:

- **Product-specific credentials:** Each product (CRM, Recruit, Flow) requires separate credentials
- **Naming convention:** Use `client` for CRM, `client-recruit` for Recruit, `client-flow` for Flow
- **Session duration:** Credentials typically last hours/days but can expire
- **Refresh when needed:** Re-run `save_curl.py` if you get authentication errors

## Multi-Client & Multi-Product Support

Each client can have data from multiple Zoho products:

```
data/
├── acme/                    # CRM data
│   └── raw/
│       ├── modules/
│       ├── workflows/
│       ├── blueprints/
│       └── functions/
├── acme-recruit/            # Recruit data
│   └── raw/
│       ├── recruit_functions/
│       ├── recruit_modules/
│       ├── recruit_workflows/
│       └── recruit_blueprints/
└── acme-flow/               # Flow data
    └── raw/
        ├── flow_functions/
        └── flow_flows/
```

The analyzer automatically discovers sibling products when analyzing CRM data.

## Available Extractors

### CRM Extractors
- **modules** - Module metadata and field definitions
- **workflows** - Workflow rules and field updates
- **blueprints** - Blueprint transitions and validations
- **functions** - Deluge function scripts

### Recruit Extractors
- **recruit_functions** - Deluge function scripts
- **recruit_modules** - Module field configurations (via HTML parsing)
- **recruit_workflows** - Workflow rules with triggers, conditions, and actions (via HTML parsing)
- **recruit_blueprints** - Blueprint process flows, transitions, and field updates (via JSON endpoints)

### Flow Extractors
- **flow_functions** - Deluge function scripts
- **flow_flows** - Flow workflow definitions

## Output Formats

The analysis produces:
- **HTML Report** (`{client}_field_analysis.html`): Interactive, self-contained report with field usage details
- **JSON Export** (`field_analysis.json`): Machine-readable analysis for AI/API consumption
- **Rosetta Stone** (`rosetta_stone.json`): Complete field name mapping
- **Markdown Files** (`modules/*.md`, `fields/*.md`): Per-module and per-field documentation

## Development

### Adding New Extractors

To add support for a new Zoho product (e.g., Desk, Creator):

1. **Create extractor directory:** `src/extractors/desk/`
2. **Inherit from BaseExtractor:** Implement `extract()` method
3. **Register in main.py:** Add to `EXTRACTORS` dict and `PRODUCT_TEST_URLS`
4. **Update PRODUCT_SOURCES:** Add to `src/analyzers/main.py` for auto-discovery
5. **Update help.py:** Add to `PRODUCTS` dict for status tracking
6. **Save credentials:** `python save_curl.py client-desk`
7. **Extract data:** `python -m src.extractors.main --client client-desk --extract desk_functions`

### Key Technical Notes

- **HTTP Client:** Uses `curl.exe` via PowerShell (Python's `requests` library corrupts Zoho cookies)
- **HTML Endpoints:** Some extractors (like `recruit_modules`) parse HTML pages, not JSON APIs
- **Status Detection:** HTML responses are valid (not errors) for HTML-based extractors
- **Header Override:** Custom headers properly override base headers for per-request customization

## Getting Help

The project includes a context-aware help system that scans your directories and shows you exactly what to do next:

```bash
python help.py              # Overview + client status
python help.py status       # Detailed per-client next steps
python help.py setup        # Credential setup guide
python help.py extract      # Extraction commands
python help.py analyze      # Analysis pipeline
python help.py products     # Multi-product guide
python help.py data         # Directory structure
python help.py all          # Show everything
```

The help system automatically detects:
- Which clients have credentials configured
- What data has been extracted
- Which analysis reports exist
- What commands to run next

## License

[Your License Here]
