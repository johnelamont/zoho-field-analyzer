# How to Analyze Zoho CRM Activity with Cowork

## 1. Extract Your Zoho CRM Data via API

You need raw exports of your CRM configuration. This means using the Zoho CRM REST API (v7) to pull down workflow rules, custom functions (Deluge scripts), module metadata, blueprint definitions, and any index files. Save them in a structured folder — for example, `data/{org-name}/raw/` with subdirectories like `workflows/`, `functions/`, `modules/`, and `blueprints/`. Workflows come back as JSON with trigger conditions, criteria, and action bindings. Functions come back as Deluge source code. An extraction script (like `extract.py`) can automate this using Zoho OAuth connections.

## 2. Build Index Files

Generate summary indexes (e.g., `all_workflows.json`, `functions_index.json`) that list every extracted item with its ID, name, and module association. These give Cowork a fast lookup table so it doesn't have to scan every file to find what it needs.

## 3. Open Cowork and Grant Folder Access

Select the folder containing your extracted data. Cowork will then be able to read all the JSON and text files directly.

## 4. Write Analysis Notes to Guide Investigation

Create a plain text file (e.g., `tempanalysis.txt`) that captures your hypotheses, groups related workflows and functions together, and documents what you already know. This gives Cowork a starting point so it can verify and expand on your observations rather than starting from scratch.

## 5. Ask Cowork to Cross-Reference Workflows Against Functions

The workflow JSON tells you *when* and *why* something fires (trigger type, module, field criteria). The function code tells you *what* it actually does (API calls, data transformations, external HTTP requests). Ask Cowork to read both sides and map them together — this is where mismatches, redundancies, and errors surface.

## 6. Look for Specific Categories of Issues

Direct Cowork to check for things like:

- Orphaned functions that no workflow calls
- Workflows pointing to deleted or renamed functions
- Inconsistent trigger criteria (e.g., one workflow filters on a field that a companion workflow omits)
- Hardcoded URLs or API keys in function code
- Functions that duplicate each other's logic
- External integrations (webhooks, REST calls) that may have been superseded

## 7. Trace End-to-End Scenarios

Pick a business process — like "dealer onboarding" or "deal closed won" — and ask Cowork to walk through every workflow and function that participates, in order. This reveals gaps in the chain, race conditions between competing workflows, or places where old and new approaches overlap.

## 8. Have Cowork Produce a Summary Document

Once the analysis is done, ask for a Word doc, spreadsheet, or structured markdown that documents the findings — the workflow-to-function mappings, the issues found, and recommendations. This becomes the reference artifact for whoever needs to clean up or maintain the CRM configuration.

---

The whole approach hinges on having the raw data already extracted and organized on disk. Once that's in place, Cowork acts as an analyst that can read and cross-reference dozens of files simultaneously — something that's painfully slow to do manually through the Zoho UI.
