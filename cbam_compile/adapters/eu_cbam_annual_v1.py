"""Swappable EU CBAM Annual Declaration XML Adapter, Treasury Hedge Ledger, & Audit ZIP Bundler.

Isolates core compliance math from DG TAXUD's definitive annual XSD schema:
- `EUAnnualCBAMAdapterV1`: Serializes CBAMRecordV1 list to `urn:eu:taxud:cbam:annual:v1` XML
- `export_treasury_q_hedge_csv`: Generates `treasury_q_hedge.csv` for Q1 2027+ mandatory 50%
  quarter-end CBAM certificate holding rule (Reg. (EU) 2023/956 Art. 22(2) as amended by Reg. 2025/2083)
- `export_audit_zip`: Produces SHA-256-sealed `cbam_audit_<year>_<EORI>.zip` with 4-year
  post-declaration retention metadata (Art. 7 & Art. 19 Reg. (EU) 2023/956)
"""

from __future__ import annotations

import csv
import hashlib
import json
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from lxml import etree

from cbam_compile.arbitrage import (
    ArbitrageClusterResult,
    CliffStatus,
    render_landed_cost_disadvantage_memo,
    render_o3ci_preflight_checklist,
)
from cbam_compile.models import CBAMRecordV1
from cbam_compile.rulepack import RulepackRepository

CBAM_XML_NS = "urn:eu:taxud:cbam:annual:v1"
NSMAP = {None: CBAM_XML_NS}


class CBAMDeclarationAdapter(Protocol):
    """Protocol allowing DG TAXUD XSD schema versions to be swapped without touching core math."""

    schema_version: str

    def serialize_xml(
        self,
        records: list[CBAMRecordV1],
        declarant_eori: str,
        reporting_year: int,
        output_path: Path,
    ) -> Path:
        ...


@dataclass(frozen=True)
class QuarterlyHedgeRow:
    reporting_year: int
    quarter: str
    quarter_end_date: str
    quarterly_net_mass_tonnes: float
    quarterly_chargeable_tco2: float
    quarterly_net_certificates: float
    cumulative_ytd_net_certificates: float
    mandatory_hedge_ratio: float
    required_quarter_end_certificates: float
    incremental_certificates_to_buy: float
    ets_reference_price_eur: float
    quarter_end_treasury_reserve_eur: float
    statutory_note: str


class EUAnnualCBAMAdapterV1:
    """Definitive Regime Annual CBAM Declaration XML serializer (v1)."""

    schema_version = "eu_cbam_annual_v1"

    def serialize_xml(
        self,
        records: list[CBAMRecordV1],
        declarant_eori: str,
        reporting_year: int,
        output_path: Path,
    ) -> Path:
        year_records = [
            r
            for r in records
            if r.customs_event.reporting_year == reporting_year
            and r.customs_event.counts_toward_50t_cliff
            and not r.customs_event.is_annex_iii_exempt
        ]

        root = etree.Element(f"{{{CBAM_XML_NS}}}CBAMAnnualDeclaration", nsmap=NSMAP)
        root.set("schemaVersion", self.schema_version)

        header = etree.SubElement(root, f"{{{CBAM_XML_NS}}}DeclarationHeader")
        etree.SubElement(header, f"{{{CBAM_XML_NS}}}DeclarantEORI").text = declarant_eori
        etree.SubElement(header, f"{{{CBAM_XML_NS}}}ReportingYear").text = str(reporting_year)
        etree.SubElement(header, f"{{{CBAM_XML_NS}}}GeneratedAtUTC").text = (
            datetime.now(timezone.utc).isoformat()
        )
        etree.SubElement(header, f"{{{CBAM_XML_NS}}}TotalImportedGoodsCount").text = str(len(year_records))

        total_mass = round(sum(r.customs_event.net_mass_tonnes for r in year_records), 6)
        total_tco2 = round(sum(r.obligation_calculation.total_chargeable_tco2 for r in year_records), 6)
        total_certs = round(sum(r.obligation_calculation.certificates_net_payable for r in year_records), 6)
        total_eur = round(sum(r.obligation_calculation.net_liability_eur for r in year_records), 2)

        summary = etree.SubElement(root, f"{{{CBAM_XML_NS}}}DeclarationSummary")
        etree.SubElement(summary, f"{{{CBAM_XML_NS}}}TotalNetMassTonnes").text = f"{total_mass:.6f}"
        etree.SubElement(summary, f"{{{CBAM_XML_NS}}}TotalChargeableEmissionsTCO2e").text = f"{total_tco2:.6f}"
        etree.SubElement(summary, f"{{{CBAM_XML_NS}}}TotalCertificatesToSurrender").text = f"{total_certs:.6f}"
        etree.SubElement(summary, f"{{{CBAM_XML_NS}}}EstimatedLiabilityEUR").text = f"{total_eur:.2f}"

        goods_el = etree.SubElement(root, f"{{{CBAM_XML_NS}}}ImportedGoods")
        for rec in year_records:
            ev = rec.customs_event
            em = rec.emissions_and_verification
            ob = rec.obligation_calculation
            prov = rec.installation_and_provenance

            item_el = etree.SubElement(goods_el, f"{{{CBAM_XML_NS}}}CBAMGoodItem")
            item_el.set("recordId", rec.record_id)
            etree.SubElement(item_el, f"{{{CBAM_XML_NS}}}MRN").text = ev.mrn
            etree.SubElement(item_el, f"{{{CBAM_XML_NS}}}DeclarationDate").text = ev.declaration_date.isoformat()
            etree.SubElement(item_el, f"{{{CBAM_XML_NS}}}CNCode").text = ev.cn_code_8
            etree.SubElement(item_el, f"{{{CBAM_XML_NS}}}CountryOfOrigin").text = ev.country_of_origin
            etree.SubElement(item_el, f"{{{CBAM_XML_NS}}}CustomsProcedure").text = ev.customs_procedure.value
            etree.SubElement(item_el, f"{{{CBAM_XML_NS}}}NetMassTonnes").text = f"{ev.net_mass_tonnes:.6f}"

            em_el = etree.SubElement(item_el, f"{{{CBAM_XML_NS}}}Emissions")
            etree.SubElement(em_el, f"{{{CBAM_XML_NS}}}CalculationMode").text = em.calculation_mode.value
            etree.SubElement(em_el, f"{{{CBAM_XML_NS}}}DirectSEE").text = f"{em.direct_see_tco2_per_t:.6f}"
            etree.SubElement(em_el, f"{{{CBAM_XML_NS}}}IndirectSEE").text = f"{em.indirect_see_tco2_per_t:.6f}"
            etree.SubElement(em_el, f"{{{CBAM_XML_NS}}}DefaultMarkupPct").text = f"{em.markup_pct:.4f}"
            etree.SubElement(em_el, f"{{{CBAM_XML_NS}}}BenchmarkColumn").text = em.benchmark_column
            etree.SubElement(em_el, f"{{{CBAM_XML_NS}}}BenchmarkValue").text = f"{em.benchmark_bm_tco2_per_t:.6f}"
            etree.SubElement(em_el, f"{{{CBAM_XML_NS}}}CBAMFactor").text = f"{ob.cbam_factor:.4f}"
            etree.SubElement(em_el, f"{{{CBAM_XML_NS}}}NetChargeableEmissionsPerT").text = (
                f"{ob.net_chargeable_emissions_per_t:.6f}"
            )
            etree.SubElement(em_el, f"{{{CBAM_XML_NS}}}CertificatesNetPayable").text = (
                f"{ob.certificates_net_payable:.6f}"
            )

            if prov.o3ci_installation_id or prov.works_name:
                inst_el = etree.SubElement(item_el, f"{{{CBAM_XML_NS}}}InstallationProvenance")
                if prov.o3ci_installation_id:
                    etree.SubElement(inst_el, f"{{{CBAM_XML_NS}}}O3CIInstallationID").text = (
                        prov.o3ci_installation_id
                    )
                if prov.works_name:
                    etree.SubElement(inst_el, f"{{{CBAM_XML_NS}}}WorksName").text = prov.works_name
                if prov.heat_cast_number_b07:
                    etree.SubElement(inst_el, f"{{{CBAM_XML_NS}}}HeatCastNumberB07").text = (
                        prov.heat_cast_number_b07
                    )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        xml_bytes = etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)
        output_path.write_bytes(xml_bytes)
        return output_path


def compute_treasury_quarterly_hedge(
    records: list[CBAMRecordV1],
    rulepack: RulepackRepository,
    *,
    hedge_ratio: float = 0.50,
) -> list[QuarterlyHedgeRow]:
    """Computes quarterly CBAM certificate holding requirements (50% YTD rule from Q1 2027+)."""
    quarter_end_suffix = {"Q1": "03-31", "Q2": "06-30", "Q3": "09-30", "Q4": "12-31"}
    by_year_q: dict[tuple[int, str], list[CBAMRecordV1]] = defaultdict(list)

    years: set[int] = set()
    for rec in records:
        ev = rec.customs_event
        if ev.is_annex_iii_exempt or not ev.counts_toward_50t_cliff:
            continue
        by_year_q[(ev.reporting_year, ev.quarter)].append(rec)
        years.add(ev.reporting_year)

    rows: list[QuarterlyHedgeRow] = []
    for year in sorted(years):
        cum_certs = 0.0
        prev_required = 0.0
        effective_ratio = hedge_ratio if year >= 2027 else 0.0
        note = (
            "Mandatory 50% YTD quarter-end holding (Art. 22(2) Reg. 2023/956 as amended by Reg. 2025/2083)"
            if year >= 2027
            else "2026 transitional settlement: certificates first purchasable Feb 2027 (0% quarter-end holding in 2026)"
        )

        for q in ("Q1", "Q2", "Q3", "Q4"):
            grp = by_year_q.get((year, q), [])
            q_mass = round(sum(r.customs_event.net_mass_tonnes for r in grp), 6)
            q_tco2 = round(sum(r.obligation_calculation.total_chargeable_tco2 for r in grp), 6)
            q_certs = round(sum(r.obligation_calculation.certificates_net_payable for r in grp), 6)
            cum_certs = round(cum_certs + q_certs, 6)

            required = round(cum_certs * effective_ratio, 6)
            incremental = round(max(0.0, required - prev_required), 6)
            prev_required = required

            ets_price = rulepack.lookup_ets_price(year, q)
            reserve_eur = round(required * ets_price, 2)

            rows.append(
                QuarterlyHedgeRow(
                    reporting_year=year,
                    quarter=q,
                    quarter_end_date=f"{year}-{quarter_end_suffix[q]}",
                    quarterly_net_mass_tonnes=q_mass,
                    quarterly_chargeable_tco2=q_tco2,
                    quarterly_net_certificates=q_certs,
                    cumulative_ytd_net_certificates=cum_certs,
                    mandatory_hedge_ratio=effective_ratio,
                    required_quarter_end_certificates=required,
                    incremental_certificates_to_buy=incremental,
                    ets_reference_price_eur=ets_price,
                    quarter_end_treasury_reserve_eur=reserve_eur,
                    statutory_note=note,
                )
            )
    return rows


def export_treasury_q_hedge_csv(
    records: list[CBAMRecordV1],
    rulepack: RulepackRepository,
    output_path: Path,
    *,
    hedge_ratio: float = 0.50,
) -> tuple[Path, list[QuarterlyHedgeRow]]:
    """Writes `treasury_q_hedge.csv` and returns the path and computed rows."""
    rows = compute_treasury_quarterly_hedge(records, rulepack, hedge_ratio=hedge_ratio)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "reporting_year",
        "quarter",
        "quarter_end_date",
        "quarterly_net_mass_tonnes",
        "quarterly_chargeable_tco2",
        "quarterly_net_certificates",
        "cumulative_ytd_net_certificates",
        "mandatory_hedge_ratio",
        "required_quarter_end_certificates",
        "incremental_certificates_to_buy",
        "ets_reference_price_eur",
        "quarter_end_treasury_reserve_eur",
        "statutory_note",
    ]
    with output_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow(r.__dict__)
    return output_path, rows


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def export_audit_zip(
    *,
    records: list[CBAMRecordV1],
    rulepack: RulepackRepository,
    arbitrage_clusters: list[ArbitrageClusterResult],
    cliff_status: CliffStatus,
    declarant_eori: str,
    reporting_year: int,
    output_dir: Path,
    adapter: CBAMDeclarationAdapter | None = None,
) -> tuple[Path, str]:
    """Produces SHA-256-sealed `cbam_audit_<year>_<EORI>.zip` with 4-year retention metadata."""
    output_dir.mkdir(parents=True, exist_ok=True)
    xml_adapter = adapter or EUAnnualCBAMAdapterV1()

    xml_filename = f"cbam_annual_declaration_{reporting_year}.xml"
    temp_xml = output_dir / f".tmp_{xml_filename}"
    xml_adapter.serialize_xml(records, declarant_eori, reporting_year, temp_xml)
    xml_bytes = temp_xml.read_bytes()
    temp_xml.unlink()

    temp_csv = output_dir / ".tmp_treasury_q_hedge.csv"
    export_treasury_q_hedge_csv(records, rulepack, temp_csv)
    csv_bytes = temp_csv.read_bytes()
    temp_csv.unlink()

    records_bytes = json.dumps(
        [r.model_dump(mode="json") for r in records], indent=2
    ).encode("utf-8")

    arbitrage_payload = {
        "reporting_year": reporting_year,
        "cliff_status": {
            "ytd_eligible_mass_tonnes": cliff_status.ytd_eligible_mass_tonnes,
            "excluded_special_procedure_mass_tonnes": cliff_status.excluded_special_procedure_mass_tonnes,
            "annex_iii_exempt_mass_tonnes": cliff_status.annex_iii_exempt_mass_tonnes,
            "electricity_or_hydrogen_tonnes": cliff_status.electricity_or_hydrogen_tonnes,
            "cliff_breached": cliff_status.cliff_breached,
            "breach_reason": cliff_status.breach_reason,
            "projected_annual_mass_tonnes": cliff_status.projected_annual_mass_tonnes,
            "days_until_projected_breach": cliff_status.days_until_projected_breach,
            "acd_early_warning": cliff_status.acd_early_warning,
            "recommended_y_code": cliff_status.recommended_y_code,
        },
        "clusters": [
            {
                **{k: (v.value if hasattr(v, "value") else v) for k, v in c.__dict__.items()}
            }
            for c in arbitrage_clusters
        ],
    }
    arbitrage_bytes = json.dumps(arbitrage_payload, indent=2).encode("utf-8")
    memo_bytes = render_landed_cost_disadvantage_memo(
        arbitrage_clusters, declarant_eori, reporting_year
    ).encode("utf-8")
    checklist_bytes = render_o3ci_preflight_checklist(
        arbitrage_clusters, reporting_year
    ).encode("utf-8")
    manifest_bytes = rulepack.get_manifest().model_dump_json(indent=2).encode("utf-8")

    members: dict[str, bytes] = {
        xml_filename: xml_bytes,
        "cbam_records_v1.json": records_bytes,
        "treasury_q_hedge.csv": csv_bytes,
        "arbitrage_report.json": arbitrage_bytes,
        "landed_cost_disadvantage_memo.md": memo_bytes,
        "o3ci_preflight_checklist.md": checklist_bytes,
        "ruleset_manifest.json": manifest_bytes,
    }

    # Statutory 4-year post-declaration retention under Reg. (EU) 2023/956 Art. 7 & Art. 19
    # Declaration for year Y is due by 30 September of year Y+1 (per Reg. 2025/2083);
    # retain until end of year Y+5 (4 full years after the year of declaration).
    declaration_year = reporting_year + 1
    retention_until = f"{declaration_year + 4}-12-31"

    audit_manifest = {
        "bundle_schema": "cbam_audit_bundle_v1",
        "declarant_eori": declarant_eori,
        "reporting_year": reporting_year,
        "declaration_deadline": f"{declaration_year}-09-30",
        "retention_period_years": 4,
        "retention_until": retention_until,
        "retention_legal_basis": "Reg. (EU) 2023/956 Art. 7(5) & Art. 19 as amended by Reg. (EU) 2025/2083",
        "sealed_at_utc": datetime.now(timezone.utc).isoformat(),
        "rulepack_sha256": rulepack.sha256,
        "files_sha256": {name: _sha256_bytes(content) for name, content in sorted(members.items())},
    }
    audit_manifest_bytes = json.dumps(audit_manifest, indent=2).encode("utf-8")

    safe_eori = declarant_eori.replace("/", "_").replace(" ", "")
    zip_path = output_dir / f"cbam_audit_{reporting_year}_{safe_eori}.zip"

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in sorted(members.items()):
            zf.writestr(name, content)
        zf.writestr("audit_manifest.json", audit_manifest_bytes)

    zip_sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    zip_path.with_suffix(".zip.sha256").write_text(
        f"{zip_sha}  {zip_path.name}\n", encoding="utf-8"
    )
    return zip_path, zip_sha
