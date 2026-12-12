# CBAM Compile · Carbon Intelligence

A responsive, dependency-free browser workspace for the existing CBAM scenario model. No CDN, analytics, upload API, login or payment service is used. Customs inputs remain in page memory; reloading or clearing the workspace discards them. Downloaded files remain on the user's device.

## Run locally

From the repository root:

```bash
python -m http.server 8080 --bind 127.0.0.1 --directory web
```

Open http://127.0.0.1:8080 in your browser. Start with the explicitly fictional sample, or upload one importer’s CSV/XML (10 MB maximum). The CSV download demonstrates the supported column schema. Search/filter suppliers, switch scenario year and verification hurdle, review exclusions, and export modeled results. Dark/light themes and reduced-motion preferences are supported.

## Checks

```bash
node --check web/app.js
node web/test_model.cjs
python -m pip install playwright
python -m playwright install chromium
python web/test_frontend.py
```

The model tests run with Node's built-in modules. The browser smoke test uses a temporary loopback server and tests interactions, downloads, local-only requests and narrow-screen overflow. It was not executable in the authoring environment because Chromium navigation was blocked by administrator policy.

## Boundaries

The browser model retains 13 embedded CN entries from the uploaded frontend; the Python CLI has its own rulepack. Rates, actuals, legal assumptions and equivalence with the CLI are not independently verified. Scenario year reprices all accepted rows rather than filtering declaration dates. Estimated actuals for uploads are synthetic assumptions, not verified supplier evidence. Unsupported codes are excluded and counted, not certified exempt. One EORI per file is required. Duplicate declarations are not automatically deduplicated; reconcile them before use. XML output is a non-registry scenario summary, JSON is not an audit ZIP, and the full MTC/annual declaration/audit archive functionality remains in the CLI. Proposed plans are not purchasable; the previous mock checkout was removed intentionally. No official legal or regulatory assurance is claimed.
