<div align="center">

<img src="docs/assets/banner.svg" alt="CBAM Compile — Customs evidence into carbon exposure intelligence" width="100%">

# CBAM Compile

**Local-first customs reconciliation, emissions-cost triage and audit evidence for EU CBAM.**

[![CI](https://github.com/SativusCrocus/cbam-compile/actions/workflows/ci.yml/badge.svg)](https://github.com/SativusCrocus/cbam-compile/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
![Rulepack](https://img.shields.io/badge/Rulepack-v2026.12-0F766E)

[Quickstart](#quickstart) · [Architecture](#architecture) · [Evidence outputs](#evidence-outputs) · [Limitations](#limitations-and-assurance)

</div>

## Why CBAM Compile?

Customs declarations, supplier emissions evidence, verification costs and certificate planning often live in separate systems. CBAM Compile brings them into a local Python CLI and SQLite WAL workspace, with versioned rule data and SHA-256 evidence hashes. It helps importers and trade-compliance teams identify which supplier clusters warrant investigation and produce reviewable records without a mandatory cloud service.

> [!IMPORTANT]
> **Engineering reference implementation, not a certified filing system.** The bundled rulepack contains a limited set of 16 CN codes, embedded example/reference price data and regulatory assumptions that require independent validation. Do not use the outputs as authoritative legal advice, verified emissions, or registry-ready declarations without review.

## Architecture

![Animated CBAM processing architecture: customs ingestion, rulepack calculation, threshold evaluation, supplier triage, evidence exports](docs/assets/workflow.svg)

The animation shows conceptual data flow, not a live execution trace. [Static architecture and trust boundaries](docs/architecture.md) are also available.

| Layer | Implementation | Responsibility |
|---|---|---|
| Intake | `customs_ingest.py` | UCC H1 / ATLAS XML, Spanish DUA text and broker CSV normalization |
| Rules | `rulepack.py` | Versioned SQLite rulepack, CN and origin lookups, benchmarks, price inputs and SHA-256 checks |
| Calculation | `math_engine.py` | DEFAULT, ACTUAL and MIXED modes; free allocation and foreign carbon-price adjustments |
| State | `models.py`, `storage.py` | Pydantic evidence records, SQLite WAL and source hashes |
| Decision | `arbitrage.py` | 50-tonne threshold monitoring, run-rate warnings and supplier/CN/origin verification economics |
| Provenance | `mtc_tracer.py` | ROI-gated mill test certificate extraction; optional OCR and explicit Gemini fallback |
| Exports | `adapters/eu_cbam_annual_v1.py` | Annual XML, quarterly hedge CSV, hash-manifest audit archive |

## Carbon Intelligence workspace

The redesigned, dependency-free browser dashboard provides local CSV/XML intake, scenario comparison, supplier triage, treasury planning and illustrative exports. See the [frontend guide](web/README.md) for setup and limitations.

```bash
python -m http.server 8080 --bind 127.0.0.1 --directory web
```

Open `http://127.0.0.1:8080`. The browser model has separate, limited 13-code coverage and is not a certified filing system.

## Quickstart

Python 3.11 or later; run from the repository root. The bundled sample inputs are for demonstration only.

```bash
git clone https://github.com/SativusCrocus/cbam-compile.git
cd cbam-compile
python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements.lock
python -m pip install --no-deps -e .
python -m pytest -q
```

```bash
cbam-compile init --eori DEMO-EORI-000001
cbam-compile ingest fixtures/sample_atlas_h1.xml
cbam-compile ingest fixtures/sample_broker_imports.csv
cbam-compile arbitrage --o3ci-summary fixtures/sample_o3ci_summary.json
cbam-compile export-audit-zip
cbam-compile export-xml
cbam-compile export-hedge
```

### Fixture walkthrough

The supplied fixture run produced the following **illustrative, not live importer** results:

| Stage | Observed result |
|---|---|
| ATLAS intake | 3 records; 46.700 t eligible; run-rate warning |
| Broker CSV intake | 5 additional records; 400.200 t eligible cumulatively; threshold warning |
| Verification triage | 2 supplier clusters: one `PURSUE_O3CI_ACTUAL`, one `LOCK_TO_DEFAULT` |
| Audit export | 8 records in a SHA-256-hashed ZIP |
| Treasury export | 4 quarterly rows |

## Evidence outputs

Generated files stay in `.cbam_workspace/` by default (excluded from Git).

| Artifact | Purpose |
|---|---|
| `cbam_state.sqlite` | Local record store |
| `eu-cbam-rules-v2026.12.sqlite` | Built rulepack and associated hash |
| `landed_cost_disadvantage_memo.md` | Supplier-level cost and verification triage |
| `o3ci_preflight_checklist.md` | Evidence acquisition checklist |
| `cbam_annual_declaration_2026.xml` | Adapter-generated declaration XML; validate externally |
| `treasury_q_hedge.csv` | Modelled quarterly certificate planning |
| `cbam_audit_2026_<EORI>.zip` | Evidence archive with integrity hashes and retention metadata |

The lockfile covers the base CLI; optional OCR and LLM integrations are not part of it. XML imports reject document type declarations and do not load external entities.

Other commands: `cbam-compile trace-mtc --help` and `cbam-compile broker-watch --help`. Optional extras: `pip install -e '.[ocr]'` and `pip install -e '.[llm]'`. Explicit `--llm-fallback` may send certificate text to Gemini when configured; never enable it on confidential documents without authorization.

## Limitations and assurance

- The rulepack models provisions attributed in the source to Regulation (EU) 2023/956, 2025/2083 and implementing regulations 2026/1740, 2025/2620, 2025/2548, 2025/2619 and 2026/2498. These references, rates, dates, thresholds and applicability have **not** been independently verified here. In particular, reference prices are not guaranteed live or official.
- Unmatched CN codes are skipped by the ingest path; absence of a match is not evidence of legal exemption. Reconcile all skipped lines independently.
- SHA-256 detects byte changes against a trusted digest; it does not prove authenticity, regulatory acceptance, or immutability. The database is not encrypted by default.
- The XML adapter requires validation against the official applicable schema and registry requirements. The threshold and cost estimates require human review. Verification decisions are economic triage, not permission to disregard statutory duties.
- CI exercises the included test suite and fixture CLI path, not comprehensive legal conformance. The base CLI uses a hash-checked runtime lock; optional provider dependencies are separate.

## Development and security

See [architecture](docs/architecture.md), [security policy](SECURITY.md) and [license](LICENSE). Keep actual customs records, supplier documents, EORI identifiers, generated audit ZIPs and API credentials outside version control. Run the fixture demo and tests before submitting changes.

---

Apache-2.0 · Local-first trade compliance engineering


## Dependency maintenance

Dependabot opens grouped weekly updates for the Python manifest and GitHub Actions. It does not maintain the custom `requirements.lock`. For Python dependency changes, regenerate and commit the lock before merging:

```sh
uv pip compile --universal --generate-hashes --no-annotate --upgrade pyproject.toml -o requirements.lock
```

The read-only Locked Dependency Audit checks every pinned base CLI dependency in `requirements.lock` on pull requests using public OSV advisories. Optional provider integrations are outside that lock. GitHub's native Dependency Review is not configured because its dependency graph endpoint is unavailable to the repository workflow. Updates are not auto-merged.
