# TechLedger How-To: Extract & Analyze

**Document type:** How-To Instructions
**Audience:** Consultant 
**Scope:** This document should get you started using the TechLedger.ai extraction process on your own Zoho client systems
**Last updated:** 2026-Apr-12

---

## Overview

At the end of this guide you should be able to extract and analyze your client's Zoho CRM, Flow, and Recruit. When you're done you'll have AI ready data and documents that show you where all your fields are used.

## How It Works

TechLedger scripts extract metadata directly from your client's Zoho environment using unpublished API endpoints. The output is a set of structured JSON and Deluge source files saved to your local drive — ready for analysis.

Because these endpoints aren't part of Zoho's standard API, the scripts authenticate by borrowing your active browser session. That means you'll log in to Zoho normally, capture the session cookie from your browser, and provide it to the scripts before running them.

**Your process, start to finish:**

1. Open a command line window in your scripts directory.
2. Log in to your client's Zoho account in your browser.
3. Navigate to Settings and capture the active session cookie.
4. Save the cookie to `curl.txt` in your scripts directory.
5. Run the extraction scripts to pull metadata from the target application.
6. Run the analysis scripts to synthesize the extracted data.
7. Repeat for each application or metadata area you need to cover.

**Command structure.** Every command follows the same pattern: `[client]` `[app]` `[meta]` — where `app` is the Zoho application (CRM, Flow, Recruit, etc.) and `meta` is the metadata area (functions, workflows, blueprints, etc.). You'll use `[client]` on every command and add `[app]` and `[meta]` as needed.

**IMPORTANT** The scripts create directories named '[client]', so be sure to keep the name simple, no spaces or special characters. You'll be repeating it a lot.

> All extraction is read-only. Nothing in your client's environment is modified.

---

## Before You Begin

### Requirements

- Python 3.10+
- Zoho CRM admin access
- Chrome or other browser that implements Chrome Inspector
- Command line tool - Powershell for Windows or Terminal for Mac/Linux.
- Sufficient local disk storage to hold the extracted files. You will need ~50MB+ for a large client application, ~7MB+ for a small one, with the average of ~23MB.

### What You'll Need

- Python is installed and runs.
- Familiarity with Python virtual environments (.venv)
- techledger-1.0.0.zip (or later)

### Estimated Time

15 - 20 minutes

---

## Steps

### Step 1: Extract your zip file and setup your environment

Extract the zip file into a local directory. Be sure you have sufficient storage for the metadata and analysis (see requirements).

Run setup.bat, or setup.sh if you're in Linux/Mac. This will use .venv to isolate the environment.

Test your setup. Go to the root directory where you installed, run the .venv command, type: python help.py. You should see a list of available commands and usage instructions.

---

### Step 2: Login to your client's Zoho account

Log in to your client's Zoho account. Navigate to CRM->Settings->APIs and SDKs

Open your inspector and click on Network. Make sure your Network record is operating.

Clear the queue, and then click API Names.

In the queue you should see an API endpoint that starts with 'modules?include=team...'.

Right click on that endpoint then select Copy->Copy as cURL(bash).

**Expected result:** At this point you should have a lot of cookie session info in your clipboard buffer.

---

### Step 3: Saving the session cookies info

Open your favorite editor, notepad or notepad++ (or from the command line - Windows only >notepad curl.txt).

Paste the cookie session data, and save the file as curl.txt. Make sure there is nothing else in this file.

From the command line type: python save_curl.py '[client]'

This prepares for the extraction.

**Expected result:** You should have a text file that starts: curl 'https://crm.zoho.com/crm/v6/settings/modules...' and ends with or contains  -H 'x-zcsrf-token: ...'

**Critical** Cookies expire — complete your extractions for a given application before moving on. When you want to extract from a different application (Flow, for example), you will need to re-save from that application. The cookie information is different for each Zoho application.

---

### Step 4: Begin your extractions

Assuming you start with CRM, your first extraction command will be: python extract.py --client '[client]' --app crm --meta all 

This will begin the extraction process for all of the metadata the scripts handle (at this time). You will see lots of output. You do have the option of extracting one meta at a time. For example, suppose you've extracted everything from CRM. Later on you change/add a workflow. You have the option to re-extract just workflows.

**Critical** You will notice the extraction scripts pause between pulling data. These values are in the code and can be defined in yaml files. DO NOT remove them or make them shorter. You are calling Zoho REST API endpoints and they are monitored — pull metadata too fast and Zoho will block you.

**Expected result**: When all is done you should see new folders and new files under the /data folder. If your client is "Joe" you'll see /data/joe/. Under data/joe you'll see 'raw' and under that you'll see crm. All data is by '[client]'/'[raw/output]'/'[application]'/'[meta]'

---

### Step 5: Create the analysis files

Once you've extracted you can run the analysis. For this you run: python analyze.py --client '[client]' --app crm

Fundamentally, the script produces extensive field cross-referencing. The field_analysis.html file and .json files provide a treasure trove of information about how module fields are used (if at all), and where.

**Expected result:** 

Primary deliverable:

`[client]_field_analysis.html` — Interactive, self-contained HTML report. Searchable/filterable field inventory across all modules showing reads, writes, evaluations, and unreferenced fields.

Machine-readable exports:

`field_analysis.json` — Full analysis data in JSON for AI/API consumption  
`analysis_summary.json` — High-level stats (total fields, referenced/unreferenced counts, etc.)  
`rosetta_stone.json` — Complete field name mapping (field labels to API names to column names)

Per-module documentation:

`[module]_synopsis.md` — One markdown file per module summarizing its fields and usage  
`INDEX.md` — Master index linking to all module synopses

Per-field documentation:

`fields/[module]_[field].md` — One markdown file per referenced field, detailing every workflow/blueprint/function that reads, writes, or evaluates it

Optional:

`[client]_flow_viz.html` — Flow visualization (if Flow data is present)

---

### Step 6: Deep dive

With the raw and output files you now have the essential materials you need to give to the AI of your choice to perform analysis, produce documentation, or generate any output your engagement requires. All output is JSON/TXT/MD, easily consumed by AI.

---

## Troubleshooting

| Symptom | Likely Cause | What to Do |
|---|---|---|
| Failure to extract | Expired or incorrect cookie session | Get a fresh copy and be sure it matches what you are trying to extract. |
| Extraction missed something | We overlooked a meta | Email us with specifics and we'll get it added ASAP. |

---

## Known Limitations

- Dynamically constructed field references (API names built at runtime) will not resolve and will be missed.
- As of version 1.0.x, Template field usage is not extracted. Books is limited to functions and workflows.

---

## Related Resources

- [TechLedger.ai](https://techledger.ai)
- [Claude.ai](https://claude.ai)
- [ChatGPT](https://chatgpt.com)

---

*TechLedger.ai — All extractions are read-only. Nothing in your Zoho environment is modified.*