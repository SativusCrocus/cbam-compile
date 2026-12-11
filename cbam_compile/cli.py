"""Typer CLI for cbam-compile.

Commands:
- cbam-compile init
- cbam-compile ingest <customs_file>
- cbam-compile arbitrage
- cbam-compile trace-mtc <mtc_pdf>
- cbam-compile export-xml
- cbam-compile export-hedge
- cbam-compile export-audit-zip
- cbam-compile broker-watch
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Literal, Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from cbam_compile.adapters.eu_cbam_annual_v1 import (
    EUAnnualCBAMAdapterV1,
    export_audit_zip,
    export_treasury_q_hedge_csv,
)
from cbam_compile.arbitrage import (
    apply_triage_to_record,
    evaluate_50t_cliff,
    render_landed_cost_disadvantage_memo,
    render_o3ci_preflight_checklist,
    run_pareto_arbitrage,
)
from cbam_compile.customs_ingest import (
    CLIFF_ELIGIBLE_PROCEDURES,
    classify_declarant_status,
    parse_customs_file,
    quarter_from_date,
)
from cbam_compile.math_engine import calculate_cbam_obligation
from cbam_compile.models import (
    ArbitrageDecision,
    ArbitrageTriage,
    CalculationMode,
    CBAMRecordV1,
    CustomsEvent,
    DeclarantInfo,
    InstallationProvenance,
)
from cbam_compile.mtc_tracer import MTCGateBlockedError, trace_mtc_document
from cbam_compile.rulepack import RULEPACK_FILENAME, RulepackRepository, build_rulepack
from cbam_compile.storage import STATE_DB_FILENAME, CBAMStateStore

app = typer.Typer(
    name="cbam-compile",
    help="Local-first EU CBAM Definitive Regime (2026+) Customs Reconciliation & Emissions Arbitrage Compiler",
    no_args_is_help=True,
)
console = Console()


def _load_workspace(workspace: Path) -> tuple[RulepackRepository, CBAMStateStore]:
    rulepack_path = workspace / RULEPACK_FILENAME
    if not rulepack_path.exists():
        console.print(
            f"[red]Rulepack missing in {workspace}. Run `cbam-compile init --workspace {workspace}` first.[/red]"
        )
        raise typer.Exit(code=1)
    repo = RulepackRepository(rulepack_path, verify=True)
    store = CBAMStateStore(workspace / STATE_DB_FILENAME)
    return repo, store


def _ingest_single_file(
    customs_file: Path,
    repo: RulepackRepository,
    store: CBAMStateStore,
    company_name: str,
) -> tuple[int, int]:
    """Parses a customs file, computes default CBAM records, and persists to SQLite WAL."""
    raw_lines = parse_customs_file(customs_file)
    o3ci_summaries = store.load_o3ci_summaries()
    manifest = repo.get_manifest()
    ingested = 0
    skipped = 0

    for line in raw_lines:
        scope = repo.lookup_cn_scope(line.cn_code_8)
        if scope is None:
            skipped += 1
            continue

        quarter = quarter_from_date(line.declaration_date)
        reporting_year = line.declaration_date.year
        is_exempt = repo.is_annex_iii_exempt(line.country_of_origin, line.declaration_date)
        counts_cliff = (line.customs_procedure in CLIFF_ELIGIBLE_PROCEDURES) and (not is_exempt)

        cluster_key = f"{line.supplier_name}|{line.cn_code_8}|{line.country_of_origin}"
        summary = o3ci_summaries.get(cluster_key)

        if summary is not None and counts_cliff:
            res = calculate_cbam_obligation(
                rulepack=repo,
                cn_code_8=line.cn_code_8,
                country_of_origin=line.country_of_origin,
                net_mass_tonnes=line.net_mass_tonnes,
                reporting_year=reporting_year,
                quarter=quarter,
                declaration_date=line.declaration_date,
                mode=CalculationMode.ACTUAL,
                actual_direct_see=float(summary["actual_direct_see"]),
                actual_indirect_see=float(summary.get("actual_indirect_see", 0.0)),
                standalone_finishing_lt_20mw=bool(summary.get("standalone_finishing_lt_20mw", False)),
                verifier_accreditation_id=summary.get("verifier_accreditation_id"),
                verification_opinion=summary.get("verification_opinion"),
            )
            prov = InstallationProvenance(
                trader_name=line.supplier_name,
                works_name=summary.get("works_name"),
                o3ci_installation_id=summary.get("o3ci_installation_id"),
                operator_country=line.country_of_origin,
                standalone_finishing_lt_20mw=bool(summary.get("standalone_finishing_lt_20mw", False)),
            )
        else:
            res = calculate_cbam_obligation(
                rulepack=repo,
                cn_code_8=line.cn_code_8,
                country_of_origin=line.country_of_origin,
                net_mass_tonnes=line.net_mass_tonnes,
                reporting_year=reporting_year,
                quarter=quarter,
                declaration_date=line.declaration_date,
                mode=CalculationMode.DEFAULT,
            )
            prov = InstallationProvenance(
                trader_name=line.supplier_name,
                operator_country=line.country_of_origin,
            )

        record = CBAMRecordV1(
            record_id=f"{line.mrn}-{line.item_number:03d}",
            ruleset_manifest=manifest,
            declarant=DeclarantInfo(
                eori=line.eori,
                company_name=company_name,
                cbam_account_or_y_code=line.cbam_account_or_y_code,
                authorized_cbam_declarant_status=classify_declarant_status(line.cbam_account_or_y_code),
            ),
            customs_event=CustomsEvent(
                mrn=line.mrn,
                item_number=line.item_number,
                declaration_date=line.declaration_date,
                reporting_year=reporting_year,
                quarter=quarter,
                cn_code_8=line.cn_code_8,
                sector=scope.sector,
                net_mass_tonnes=line.net_mass_tonnes,
                country_of_origin=line.country_of_origin,
                customs_procedure=line.customs_procedure,
                supplier_name=line.supplier_name,
                source_format=line.source_format,
                source_file_sha256=line.source_file_sha256,
                counts_toward_50t_cliff=counts_cliff,
                exempt_from_50t_threshold=scope.exempt_from_50t_threshold,
                is_annex_iii_exempt=is_exempt,
            ),
            arbitrage_triage=ArbitrageTriage(
                cluster_key=cluster_key,
                default_cost_eur=res.obligation.net_liability_eur,
                estimated_actual_cost_eur=res.obligation.net_liability_eur,
                gross_savings_eur=0.0,
                verification_hurdle_eur=5000.0,
                hurdle_mode="SHARED_O3CI",
                net_roi_eur=-5000.0,
                decision=(
                    ArbitrageDecision.LOCK_TO_DEFAULT
                    if counts_cliff
                    else ArbitrageDecision.EXEMPT_OR_OUT_OF_SCOPE
                ),
                mtc_trace_triggered=False,
            ),
            installation_and_provenance=prov,
            emissions_and_verification=res.emissions,
            obligation_calculation=res.obligation,
        )
        store.upsert_record(record)
        ingested += 1

    if raw_lines:
        store.mark_file_ingested(
            raw_lines[0].source_file_sha256,
            customs_file.name,
            raw_lines[0].source_format,
            ingested,
        )
    return ingested, skipped


@app.command("init")
def cmd_init(
    workspace: Path = typer.Option(Path(".cbam_workspace"), "--workspace", "-w", help="Local workspace directory"),
    eori: str = typer.Option("DEMO-EORI-000001", "--eori", help="Declarant EORI number"),
    company_name: str = typer.Option("RheinMetallbau Import GmbH", "--company", help="Declarant legal name"),
) -> None:
    """Initialize local SQLite WAL workspace and build SHA-256-verified EU CBAM v2026.12 rulepack."""
    db_path, digest = build_rulepack(workspace)
    store = CBAMStateStore(workspace / STATE_DB_FILENAME)
    store.set_meta("declarant_eori", eori.strip().upper())
    store.set_meta("company_name", company_name.strip())

    console.print(
        Panel.fit(
            f"[bold green]CBAM Workspace Initialized[/bold green]\n"
            f"Workspace : {workspace.resolve()}\n"
            f"Rulepack  : {db_path.name}\n"
            f"SHA-256   : {digest}\n"
            f"State DB  : {STATE_DB_FILENAME} (SQLite WAL)\n"
            f"Declarant : {company_name} ({eori.upper()})",
            title="cbam-compile init",
        )
    )


@app.command("ingest")
def cmd_ingest(
    customs_file: Path = typer.Argument(..., exists=True, readable=True, help="ATLAS XML, UCC H1 XML, Spanish DUA, or Broker CSV"),
    workspace: Path = typer.Option(Path(".cbam_workspace"), "--workspace", "-w"),
    o3ci_summary: Optional[Path] = typer.Option(None, "--o3ci-summary", help="Optional O3CI verified actuals JSON"),
    reporting_year: int = typer.Option(2026, "--year", "-y"),
) -> None:
    """Ingest customs declarations and evaluate the 50-tonne special-procedure cliff."""
    repo, store = _load_workspace(workspace)

    if o3ci_summary is not None:
        payload = json.loads(o3ci_summary.read_text(encoding="utf-8"))
        entries = payload if isinstance(payload, list) else payload.get("installations", [])
        for entry in entries:
            store.upsert_o3ci_summary(entry)

    company_name = store.get_meta("company_name", "EU Importer GmbH") or "EU Importer GmbH"
    ingested, skipped = _ingest_single_file(customs_file, repo, store, company_name)

    records = store.load_records(reporting_year=reporting_year)
    cliff = evaluate_50t_cliff(records, reporting_year=reporting_year)

    style = "bold red" if cliff.cliff_breached else ("bold yellow" if cliff.acd_early_warning else "bold green")
    console.print(
        Panel.fit(
            f"File ingested       : {customs_file.name} ({ingested} Annex I items, {skipped} out-of-scope skipped)\n"
            f"Cliff-eligible YTD  : [bold]{cliff.ytd_eligible_mass_tonnes:.3f} t[/bold] / 50.000 t\n"
            f"Special-proc excl.  : {cliff.excluded_special_procedure_mass_tonnes:.3f} t (Warehousing/Transit/IP Entry)\n"
            f"Annex III exempt    : {cliff.annex_iii_exempt_mass_tonnes:.3f} t\n"
            f"Projected annual    : {cliff.projected_annual_mass_tonnes:.1f} t/yr\n"
            f"Recommended Y-code  : [{style}]{cliff.recommended_y_code}[/{style}]\n"
            f"Status              : [{style}]{cliff.advisory_message}[/{style}]",
            title=f"cbam-compile ingest ({reporting_year})",
        )
    )


@app.command("arbitrage")
def cmd_arbitrage(
    workspace: Path = typer.Option(Path(".cbam_workspace"), "--workspace", "-w"),
    o3ci_summary: Optional[Path] = typer.Option(None, "--o3ci-summary", help="Optional O3CI actuals JSON to load"),
    solo_hurdle: float = typer.Option(20_000.0, "--solo-hurdle", help="Solo verification cost hurdle (EUR)"),
    shared_hurdle: float = typer.Option(5_000.0, "--shared-hurdle", help="Shared O3CI verification cost hurdle (EUR)"),
    hurdle_mode: Literal["SHARED_O3CI", "SOLO_VERIFICATION"] = typer.Option("SHARED_O3CI", "--hurdle-mode"),
    reporting_year: int = typer.Option(2026, "--year", "-y"),
) -> None:
    """Rank (supplier, CN, origin) clusters by CBAM verification ROI and emit memo + O3CI checklist."""
    repo, store = _load_workspace(workspace)

    if o3ci_summary is not None:
        payload = json.loads(o3ci_summary.read_text(encoding="utf-8"))
        entries = payload if isinstance(payload, list) else payload.get("installations", [])
        for entry in entries:
            store.upsert_o3ci_summary(entry)

    records = store.load_records(reporting_year=reporting_year)
    o3ci_map = store.load_o3ci_summaries()
    clusters = run_pareto_arbitrage(
        records=records,
        rulepack=repo,
        o3ci_summaries=o3ci_map,
        solo_hurdle_eur=solo_hurdle,
        shared_o3ci_hurdle_eur=shared_hurdle,
        hurdle_mode=hurdle_mode,
    )

    cluster_map = {c.cluster_key: c for c in clusters}
    for rec in records:
        store.upsert_record(apply_triage_to_record(rec, cluster_map))

    eori = store.get_meta("declarant_eori", "DEMO-EORI-000001") or "DEMO-EORI-000001"
    memo_path = workspace / "landed_cost_disadvantage_memo.md"
    checklist_path = workspace / "o3ci_preflight_checklist.md"
    memo_path.write_text(
        render_landed_cost_disadvantage_memo(clusters, eori, reporting_year), encoding="utf-8"
    )
    checklist_path.write_text(
        render_o3ci_preflight_checklist(clusters, reporting_year), encoding="utf-8"
    )

    table = Table(title=f"CBAM Pareto Emissions Arbitrage ({reporting_year} | {hurdle_mode})")
    table.add_column("Supplier", style="cyan")
    table.add_column("CN Code")
    table.add_column("Origin")
    table.add_column("Mass (t)", justify="right")
    table.add_column("Default (EUR)", justify="right")
    table.add_column("Actual Est. (EUR)", justify="right")
    table.add_column("Gross Savings", justify="right")
    table.add_column("Net ROI", justify="right")
    table.add_column("Decision")

    for c in clusters:
        dec_style = "bold green" if c.decision == ArbitrageDecision.PURSUE_O3CI_ACTUAL else "bold yellow"
        table.add_row(
            c.supplier_name,
            c.cn_code_8,
            c.country_of_origin,
            f"{c.total_mass_tonnes:,.2f}",
            f"€{c.default_cost_eur:,.2f}",
            f"€{c.estimated_actual_cost_eur:,.2f}",
            f"€{c.gross_savings_eur:,.2f}",
            f"€{c.net_roi_eur:,.2f}",
            f"[{dec_style}]{c.decision.value}[/{dec_style}]",
        )
    console.print(table)
    console.print(f"Memo written      : {memo_path}")
    console.print(f"Checklist written : {checklist_path}")


@app.command("trace-mtc")
def cmd_trace_mtc(
    mtc_pdf: Path = typer.Argument(..., exists=True, readable=True, help="EN 10204 3.1 MTC PDF or text"),
    cluster_key: str = typer.Option(..., "--cluster", "-c", help="Target cluster 'Supplier|CN8|Origin'"),
    workspace: Path = typer.Option(Path(".cbam_workspace"), "--workspace", "-w"),
    force: bool = typer.Option(False, "--force", help="Override arbitrage ROI gate"),
    llm_fallback: bool = typer.Option(False, "--llm-fallback", help="Enable Gemini Flash-Lite fallback"),
) -> None:
    """Gated EN 10204 3.1 / EN 10168 MTC tracer for above-breakeven trader-sourced SKUs."""
    _, store = _load_workspace(workspace)
    records = store.load_records()
    matching = [r for r in records if r.arbitrage_triage.cluster_key == cluster_key]
    if not matching:
        console.print(f"[red]Cluster not found in workspace: {cluster_key}[/red]")
        raise typer.Exit(code=1)

    decision = matching[0].arbitrage_triage.decision
    origin = matching[0].customs_event.country_of_origin
    supplier = matching[0].customs_event.supplier_name

    try:
        prov = trace_mtc_document(
            mtc_pdf,
            arbitrage_decision=decision,
            trader_name_hint=supplier,
            operator_country_hint=origin,
            force=force,
            use_llm_fallback=llm_fallback,
        )
    except MTCGateBlockedError as exc:
        console.print(f"[bold yellow]GATE BLOCKED:[/bold yellow] {exc}")
        raise typer.Exit(code=2)

    store.save_mtc_trace(cluster_key, prov)
    for rec in matching:
        updated_prov = rec.installation_and_provenance.model_copy(
            update={
                "works_name": prov.works_name,
                "works_address": prov.works_address,
                "heat_cast_number_b07": prov.heat_cast_number_b07,
                "alloy_grade_b02": prov.alloy_grade_b02,
                "chemical_composition_c71_c92": prov.chemical_composition_c71_c92,
                "mtc_evidence_sha256": prov.mtc_evidence_sha256,
                "extraction_engine": prov.extraction_engine,
            }
        )
        store.upsert_record(rec.model_copy(update={"installation_and_provenance": updated_prov}))

    console.print(
        Panel.fit(
            f"[bold green]MTC Provenance Extracted ({prov.extraction_engine})[/bold green]\n"
            f"Cluster     : {cluster_key}\n"
            f"Works (A01) : {prov.works_name}\n"
            f"Address(A02): {prov.works_address}\n"
            f"Heat (B07)  : {prov.heat_cast_number_b07}\n"
            f"Grade (B02) : {prov.alloy_grade_b02}\n"
            f"Chem (C71+) : {json.dumps(prov.chemical_composition_c71_c92)}\n"
            f"Evidence SHA: {prov.mtc_evidence_sha256}",
            title="cbam-compile trace-mtc",
        )
    )


@app.command("export-xml")
def cmd_export_xml(
    workspace: Path = typer.Option(Path(".cbam_workspace"), "--workspace", "-w"),
    output: Optional[Path] = typer.Option(None, "--output", "-o"),
    reporting_year: int = typer.Option(2026, "--year", "-y"),
) -> None:
    """Export definitive regime annual CBAM declaration XML via swappable DG TAXUD adapter."""
    _, store = _load_workspace(workspace)
    records = store.load_records(reporting_year=reporting_year)
    eori = store.get_meta("declarant_eori", "DEMO-EORI-000001") or "DEMO-EORI-000001"
    out_path = output or (workspace / f"cbam_annual_declaration_{reporting_year}.xml")
    EUAnnualCBAMAdapterV1().serialize_xml(records, eori, reporting_year, out_path)
    console.print(f"[green]XML exported:[/green] {out_path}")


@app.command("export-hedge")
def cmd_export_hedge(
    workspace: Path = typer.Option(Path(".cbam_workspace"), "--workspace", "-w"),
    output: Optional[Path] = typer.Option(None, "--output", "-o"),
) -> None:
    """Export Q1 2027+ mandatory 50% quarter-end certificate holding treasury hedge ledger."""
    repo, store = _load_workspace(workspace)
    records = store.load_records()
    out_path = output or (workspace / "treasury_q_hedge.csv")
    path, rows = export_treasury_q_hedge_csv(records, repo, out_path)
    console.print(f"[green]Treasury hedge ledger exported:[/green] {path} ({len(rows)} quarterly rows)")


@app.command("export-audit-zip")
def cmd_export_audit_zip(
    workspace: Path = typer.Option(Path(".cbam_workspace"), "--workspace", "-w"),
    output_dir: Optional[Path] = typer.Option(None, "--output-dir", "-o"),
    reporting_year: int = typer.Option(2026, "--year", "-y"),
) -> None:
    """Build SHA-256-sealed cbam_audit_<year>_<EORI>.zip with 4-year post-declaration retention."""
    repo, store = _load_workspace(workspace)
    records = store.load_records(reporting_year=reporting_year)
    o3ci_map = store.load_o3ci_summaries()
    cliff = evaluate_50t_cliff(records, reporting_year=reporting_year)
    clusters = run_pareto_arbitrage(records=records, rulepack=repo, o3ci_summaries=o3ci_map)
    eori = store.get_meta("declarant_eori", "DEMO-EORI-000001") or "DEMO-EORI-000001"
    target_dir = output_dir or workspace

    zip_path, zip_sha = export_audit_zip(
        records=records,
        rulepack=repo,
        arbitrage_clusters=clusters,
        cliff_status=cliff,
        declarant_eori=eori,
        reporting_year=reporting_year,
        output_dir=target_dir,
    )
    console.print(
        Panel.fit(
            f"[bold green]Statutory CBAM Audit Bundle Sealed[/bold green]\n"
            f"Bundle    : {zip_path}\n"
            f"SHA-256   : {zip_sha}\n"
            f"Retention : 4 years post-declaration (through {reporting_year + 5}-12-31)\n"
            f"Records   : {len(records)} cbam_record_v1 entries",
            title="cbam-compile export-audit-zip",
        )
    )


@app.command("broker-watch")
def cmd_broker_watch(
    watch_dir: Path = typer.Option(Path("broker_drop"), "--dir", "-d", help="Directory to watch for broker CSV/XML/DUA files"),
    workspace: Path = typer.Option(Path(".cbam_workspace"), "--workspace", "-w"),
    interval_seconds: float = typer.Option(5.0, "--interval", help="Polling interval in seconds"),
    once: bool = typer.Option(False, "--once", help="Run a single scan pass and exit"),
    reporting_year: int = typer.Option(2026, "--year", "-y"),
) -> None:
    """Watch a local drop folder for new customs broker files and auto-ingest idempotently."""
    repo, store = _load_workspace(workspace)
    watch_dir.mkdir(parents=True, exist_ok=True)
    company_name = store.get_meta("company_name", "EU Importer GmbH") or "EU Importer GmbH"
    supported_ext = {".xml", ".csv", ".dua", ".txt"}

    while True:
        new_files = 0
        for candidate in sorted(watch_dir.iterdir()):
            if not candidate.is_file() or candidate.suffix.lower() not in supported_ext:
                continue
            from cbam_compile.rulepack import compute_file_sha256

            f_sha = compute_file_sha256(candidate)
            if store.is_file_ingested(f_sha):
                continue
            ingested, _ = _ingest_single_file(candidate, repo, store, company_name)
            new_files += 1
            console.print(f"[green]Auto-ingested[/green] {candidate.name} ({ingested} items)")

        if new_files > 0 or once:
            records = store.load_records(reporting_year=reporting_year)
            cliff = evaluate_50t_cliff(records, reporting_year=reporting_year)
            console.print(
                f"[cyan]broker-watch scan complete[/cyan] | new_files={new_files} | "
                f"YTD_cliff={cliff.ytd_eligible_mass_tonnes:.3f}t/50t | Y-code={cliff.recommended_y_code}"
            )
        if once:
            break
        time.sleep(interval_seconds)


if __name__ == "__main__":
    app()
