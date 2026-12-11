# Architecture and trust boundaries

```mermaid
flowchart TD
    A[H1 / ATLAS XML, DUA text, broker CSV] --> B[Customs parser]
    R[Built SQLite rulepack + SHA-256 check] --> C[Obligation engine]
    B --> C
    O[Optional O3CI summary] --> C
    C --> D[(Pydantic records / SQLite WAL)]
    D --> E[Threshold and run-rate monitoring]
    D --> F[Supplier / CN / origin ROI triage]
    O --> F
    F --> G{Verification economics}
    G -->|Pursue actual| H[MTC provenance tracer]
    G -->|Lock to default| I[Default calculation remains]
    H --> D
    H -. Explicit opt-in only .-> X[External Gemini API]
    F --> J[Memo and O3CI checklist]
    D --> K[XML / quarterly CSV / audit ZIP]
    E --> K
    F --> K
```

## Boundaries

- **Untrusted input:** customs files, MTCs and O3CI JSON. Treat the data as unverified; reconcile omissions and validate against official sources.
- **Local workspace:** SQLite state and rulepack, including commercially sensitive identifiers. Protect the directory using host-level access controls, backups and encryption as appropriate.
- **Optional external service:** MTC fallback sends document text to Gemini only if explicitly enabled and configured. The core fixture path needs no API key.
- **Evidence output:** hashes establish integrity against a separately trusted digest, not origin authenticity. XML is adapter output and must be validated independently.

## Command flow

`init` builds rules and state; `ingest` parses and calculates records; `arbitrage` ranks clusters and writes triage; `trace-mtc` can enrich provenance; `export-xml`, `export-hedge` and `export-audit-zip` serialize results. `broker-watch` monitors incoming files. A `LOCK_TO_DEFAULT` decision is an economic recommendation rather than a legal exemption. MTC tracing can be overridden with `--force`; use only under a controlled review process.

## Scope of the supplied rulepack

The embedded data covers 16 CN codes and selected origins, benchmarks and reference prices, not all possible Annex I entries. The source includes forward-looking values and regulatory assumptions; verify every applicable input against authoritative EU materials before operational use. No external registry submission is implemented by the export commands.
