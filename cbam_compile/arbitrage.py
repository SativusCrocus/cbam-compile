"""50-Tonne Cliff Guard & Pareto Emissions Arbitrage Engine.

Implements:
1. 50-tonne cumulative net-mass cliff guard (Reg. (EU) 2025/2083 Art. 2a):
   - Counts ONLY RELEASE_FOR_FREE_CIRCULATION and INWARD_PROCESSING_DISCHARGE
   - Zero exemption for electricity (27160000) and hydrogen (28041000)
   - 120-180 day ACD (Authorised CBAM Declarant) run-rate early warning
2. Pareto (supplier, cn_code_8, country_of_origin) break-even ranker:
   - Compares IR 2026/1740 default liability vs O3CI verified actual liability
   - Evaluates against configurable solo (€20,000) or shared O3CI (€5,000) verification hurdles
3. Generates 1-page "Landed-Cost Disadvantage Memo" & O3CI Pre-Flight Checklist
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Literal, Optional

from cbam_compile.math_engine import calculate_cbam_obligation
from cbam_compile.models import (
    ArbitrageDecision,
    ArbitrageTriage,
    CalculationMode,
    CBAMRecordV1,
)
from cbam_compile.rulepack import RulepackRepository

MASS_CLIFF_TONNES = 50.0
ACD_LEAD_TIME_MIN_DAYS = 120
ACD_LEAD_TIME_MAX_DAYS = 180

# Conservative industry-quartile actual-to-default ratios used ONLY when no O3CI summary is loaded yet
ESTIMATED_ACTUAL_DIRECT_BY_SECTOR_RATIO: dict[str, float] = {
    "iron_steel": 0.55,
    "aluminium": 0.90,
    "cement": 0.85,
    "fertilisers": 0.82,
    "hydrogen": 0.70,
    "electricity": 0.85,
}


@dataclass(frozen=True)
class CliffStatus:
    reporting_year: int
    as_of_date: date
    ytd_eligible_mass_tonnes: float
    excluded_special_procedure_mass_tonnes: float
    annex_iii_exempt_mass_tonnes: float
    electricity_or_hydrogen_tonnes: float
    cliff_breached: bool
    breach_reason: Optional[str]
    projected_annual_mass_tonnes: float
    days_until_projected_breach: Optional[int]
    acd_early_warning: bool
    recommended_y_code: Literal["Y128", "Y137", "Y238"]
    advisory_message: str


@dataclass(frozen=True)
class ArbitrageClusterResult:
    cluster_key: str
    supplier_name: str
    cn_code_8: str
    country_of_origin: str
    sector: str
    total_mass_tonnes: float
    record_count: int
    default_cost_eur: float
    estimated_actual_cost_eur: float
    gross_savings_eur: float
    savings_per_tonne_eur: float
    solo_hurdle_eur: float
    shared_o3ci_hurdle_eur: float
    active_hurdle_eur: float
    hurdle_mode: Literal["SOLO_VERIFICATION", "SHARED_O3CI"]
    net_roi_eur: float
    solo_net_roi_eur: float
    shared_o3ci_net_roi_eur: float
    decision: ArbitrageDecision
    has_o3ci_summary: bool
    o3ci_installation_id: Optional[str]
    mtc_trace_eligible: bool


def evaluate_50t_cliff(
    records: list[CBAMRecordV1],
    reporting_year: int,
    as_of_date: Optional[date] = None,
) -> CliffStatus:
    """Evaluates cumulative CBAM net mass against the 50-tonne cliff and 120-180d ACD lead time."""
    year_records = [r for r in records if r.customs_event.reporting_year == reporting_year]
    if as_of_date is None:
        if year_records:
            as_of_date = max(r.customs_event.declaration_date for r in year_records)
        else:
            as_of_date = date(reporting_year, 1, 1)

    eligible_mass = 0.0
    excluded_proc_mass = 0.0
    annex_iii_mass = 0.0
    elec_h2_mass = 0.0

    for rec in year_records:
        ev = rec.customs_event
        if ev.is_annex_iii_exempt:
            annex_iii_mass += ev.net_mass_tonnes
            continue
        if not ev.counts_toward_50t_cliff:
            excluded_proc_mass += ev.net_mass_tonnes
            continue
        if ev.exempt_from_50t_threshold:
            elec_h2_mass += ev.net_mass_tonnes
        else:
            eligible_mass += ev.net_mass_tonnes

    year_start = date(reporting_year, 1, 1)
    days_elapsed = max(1, (as_of_date - year_start).days + 1)
    daily_rate = eligible_mass / days_elapsed
    projected_annual = round(daily_rate * 365.0, 3)

    cliff_breached = False
    breach_reason: Optional[str] = None
    days_until_breach: Optional[int] = None
    acd_early_warning = False

    if elec_h2_mass > 0.0:
        cliff_breached = True
        breach_reason = "ELECTRICITY_OR_HYDROGEN_ZERO_EXEMPTION"
        days_until_breach = 0
        acd_early_warning = True
        recommended_y_code: Literal["Y128", "Y137", "Y238"] = "Y128"
        advisory = (
            f"IMMEDIATE CBAM SCOPE: {elec_h2_mass:.3f} t of electricity/hydrogen imported "
            f"(zero 50-tonne de minimis exemption under Reg. (EU) 2025/2083). Authorised CBAM Declarant (Y128) mandatory."
        )
    elif eligible_mass >= MASS_CLIFF_TONNES:
        cliff_breached = True
        breach_reason = "CUMULATIVE_MASS_EXCEEDED_50T"
        days_until_breach = 0
        acd_early_warning = True
        recommended_y_code = "Y128"
        advisory = (
            f"50t CLIFF BREACHED ({eligible_mass:.3f} t >= 50.000 t). "
            f"Y137 de minimis is invalid; declare under Authorised CBAM Declarant (Y128) or pending Y238."
        )
    else:
        if daily_rate > 0.0:
            remaining = MASS_CLIFF_TONNES - eligible_mass
            days_until_breach = int(remaining / daily_rate)
            if projected_annual >= MASS_CLIFF_TONNES and days_until_breach <= ACD_LEAD_TIME_MAX_DAYS:
                acd_early_warning = True
                recommended_y_code = "Y238"
                advisory = (
                    f"ACD RUN-RATE WARNING: {eligible_mass:.3f} t YTD projects {projected_annual:.1f} t/yr "
                    f"(est. breach in {days_until_breach} days, inside the {ACD_LEAD_TIME_MIN_DAYS}-{ACD_LEAD_TIME_MAX_DAYS} day "
                    f"ACD authorisation lead window). File Authorised CBAM Declarant application now."
                )
            else:
                recommended_y_code = "Y137"
                advisory = (
                    f"BELOW 50t CLIFF ({eligible_mass:.3f} t YTD; projected {projected_annual:.1f} t/yr). "
                    f"Y137 de minimis currently valid."
                )
        else:
            recommended_y_code = "Y137"
            advisory = "No cliff-eligible CBAM imports recorded yet. Y137 de minimis currently valid."

    return CliffStatus(
        reporting_year=reporting_year,
        as_of_date=as_of_date,
        ytd_eligible_mass_tonnes=round(eligible_mass, 6),
        excluded_special_procedure_mass_tonnes=round(excluded_proc_mass, 6),
        annex_iii_exempt_mass_tonnes=round(annex_iii_mass, 6),
        electricity_or_hydrogen_tonnes=round(elec_h2_mass, 6),
        cliff_breached=cliff_breached,
        breach_reason=breach_reason,
        projected_annual_mass_tonnes=projected_annual,
        days_until_projected_breach=days_until_breach,
        acd_early_warning=acd_early_warning,
        recommended_y_code=recommended_y_code,
        advisory_message=advisory,
    )


def run_pareto_arbitrage(
    *,
    records: list[CBAMRecordV1],
    rulepack: RulepackRepository,
    o3ci_summaries: Optional[dict[str, dict]] = None,
    solo_hurdle_eur: float = 20_000.0,
    shared_o3ci_hurdle_eur: float = 5_000.0,
    hurdle_mode: Literal["SOLO_VERIFICATION", "SHARED_O3CI"] = "SHARED_O3CI",
) -> list[ArbitrageClusterResult]:
    """Ranks (supplier, cn_code_8, country_of_origin) clusters by net CBAM verification ROI."""
    summaries = o3ci_summaries or {}
    grouped: dict[tuple[str, str, str], list[CBAMRecordV1]] = defaultdict(list)

    for rec in records:
        ev = rec.customs_event
        if ev.is_annex_iii_exempt or not ev.counts_toward_50t_cliff:
            continue
        key = (ev.supplier_name, ev.cn_code_8, ev.country_of_origin)
        grouped[key].append(rec)

    active_hurdle = solo_hurdle_eur if hurdle_mode == "SOLO_VERIFICATION" else shared_o3ci_hurdle_eur
    results: list[ArbitrageClusterResult] = []

    for (supplier, cn_code, origin), grp in grouped.items():
        cluster_key = f"{supplier}|{cn_code}|{origin}"
        summary = summaries.get(cluster_key)
        sector = grp[0].customs_event.sector
        total_mass = sum(r.customs_event.net_mass_tonnes for r in grp)

        default_cost = 0.0
        actual_cost = 0.0

        for r in grp:
            ev = r.customs_event
            def_res = calculate_cbam_obligation(
                rulepack=rulepack,
                cn_code_8=ev.cn_code_8,
                country_of_origin=ev.country_of_origin,
                net_mass_tonnes=ev.net_mass_tonnes,
                reporting_year=ev.reporting_year,
                quarter=ev.quarter,
                declaration_date=ev.declaration_date,
                mode=CalculationMode.DEFAULT,
            )
            default_cost += def_res.obligation.net_liability_eur

            if summary is not None:
                act_direct = float(summary["actual_direct_see"])
                act_indirect = float(summary.get("actual_indirect_see", 0.0))
                lt_20mw = bool(summary.get("standalone_finishing_lt_20mw", False))
            else:
                # Fallback estimate when supplier has not yet submitted O3CI actuals
                def_lookup = rulepack.lookup_default_emissions(ev.cn_code_8, ev.country_of_origin)
                ratio = ESTIMATED_ACTUAL_DIRECT_BY_SECTOR_RATIO.get(sector, 0.75)
                act_direct = round(def_lookup.direct_see * ratio, 4)
                act_indirect = round(def_lookup.indirect_see * ratio, 4)
                lt_20mw = False

            act_res = calculate_cbam_obligation(
                rulepack=rulepack,
                cn_code_8=ev.cn_code_8,
                country_of_origin=ev.country_of_origin,
                net_mass_tonnes=ev.net_mass_tonnes,
                reporting_year=ev.reporting_year,
                quarter=ev.quarter,
                declaration_date=ev.declaration_date,
                mode=CalculationMode.ACTUAL,
                actual_direct_see=act_direct,
                actual_indirect_see=act_indirect,
                standalone_finishing_lt_20mw=lt_20mw,
            )
            actual_cost += act_res.obligation.net_liability_eur

        default_cost = round(default_cost, 2)
        actual_cost = round(actual_cost, 2)
        gross_savings = round(default_cost - actual_cost, 2)
        savings_per_t = round(gross_savings / total_mass, 2) if total_mass > 0 else 0.0
        net_roi = round(gross_savings - active_hurdle, 2)
        solo_roi = round(gross_savings - solo_hurdle_eur, 2)
        shared_roi = round(gross_savings - shared_o3ci_hurdle_eur, 2)

        decision = (
            ArbitrageDecision.PURSUE_O3CI_ACTUAL
            if net_roi > 0.0
            else ArbitrageDecision.LOCK_TO_DEFAULT
        )

        results.append(
            ArbitrageClusterResult(
                cluster_key=cluster_key,
                supplier_name=supplier,
                cn_code_8=cn_code,
                country_of_origin=origin,
                sector=sector,
                total_mass_tonnes=round(total_mass, 4),
                record_count=len(grp),
                default_cost_eur=default_cost,
                estimated_actual_cost_eur=actual_cost,
                gross_savings_eur=gross_savings,
                savings_per_tonne_eur=savings_per_t,
                solo_hurdle_eur=solo_hurdle_eur,
                shared_o3ci_hurdle_eur=shared_o3ci_hurdle_eur,
                active_hurdle_eur=active_hurdle,
                hurdle_mode=hurdle_mode,
                net_roi_eur=net_roi,
                solo_net_roi_eur=solo_roi,
                shared_o3ci_net_roi_eur=shared_roi,
                decision=decision,
                has_o3ci_summary=summary is not None,
                o3ci_installation_id=summary.get("o3ci_installation_id") if summary else None,
                mtc_trace_eligible=(decision == ArbitrageDecision.PURSUE_O3CI_ACTUAL),
            )
        )

    results.sort(key=lambda c: c.net_roi_eur, reverse=True)
    return results


def apply_triage_to_record(
    record: CBAMRecordV1,
    cluster_map: dict[str, ArbitrageClusterResult],
) -> CBAMRecordV1:
    """Returns a copy of CBAMRecordV1 updated with its Pareto arbitrage triage decision."""
    ev = record.customs_event
    cluster_key = f"{ev.supplier_name}|{ev.cn_code_8}|{ev.country_of_origin}"
    if ev.is_annex_iii_exempt or not ev.counts_toward_50t_cliff or cluster_key not in cluster_map:
        triage = ArbitrageTriage(
            cluster_key=cluster_key,
            default_cost_eur=0.0,
            estimated_actual_cost_eur=0.0,
            gross_savings_eur=0.0,
            verification_hurdle_eur=0.0,
            hurdle_mode="SHARED_O3CI",
            net_roi_eur=0.0,
            decision=ArbitrageDecision.EXEMPT_OR_OUT_OF_SCOPE,
            mtc_trace_triggered=False,
        )
    else:
        c = cluster_map[cluster_key]
        triage = ArbitrageTriage(
            cluster_key=c.cluster_key,
            default_cost_eur=c.default_cost_eur,
            estimated_actual_cost_eur=c.estimated_actual_cost_eur,
            gross_savings_eur=c.gross_savings_eur,
            verification_hurdle_eur=c.active_hurdle_eur,
            hurdle_mode=c.hurdle_mode,
            net_roi_eur=c.net_roi_eur,
            decision=c.decision,
            mtc_trace_triggered=c.mtc_trace_eligible,
        )
    return record.model_copy(update={"arbitrage_triage": triage})


def render_landed_cost_disadvantage_memo(
    clusters: list[ArbitrageClusterResult],
    declarant_eori: str,
    reporting_year: int,
) -> str:
    """Generates a 1-page commercial Landed-Cost Disadvantage Memo for above-breakeven SKUs."""
    targets = [c for c in clusters if c.decision == ArbitrageDecision.PURSUE_O3CI_ACTUAL]
    locked = [c for c in clusters if c.decision == ArbitrageDecision.LOCK_TO_DEFAULT]
    total_gross_savings = sum(c.gross_savings_eur for c in targets)
    total_net_roi = sum(c.net_roi_eur for c in targets)

    lines = [
        f"# EU CBAM Landed-Cost Disadvantage Memo ({reporting_year})",
        "",
        f"**Declarant EORI:** `{declarant_eori}` | **Regime:** EU CBAM Definitive Regime (Reg. (EU) 2023/956 & 2025/2083)",
        "",
        "## Executive Commercial Summary",
        f"Under IR (EU) 2026/1740 default emission values (including statutory default markups and Column A `BM*` benchmarks), "
        f"unverified imports create a direct landed-cost surcharge. Across **{len(targets)} above-breakeven supplier-CN cluster(s)**, "
        f"transitioning to O3CI-verified actual emissions unlocks **€{total_gross_savings:,.2f}** in gross CBAM certificate savings "
        f"(**€{total_net_roi:,.2f}** net ROI after verification hurdles). **{len(locked)} sub-breakeven cluster(s)** are locked to default values "
        f"to avoid negative-ROI verification spend.",
        "",
        "## Priority O3CI Verification Targets (Positive ROI)",
        "",
        "| Supplier | CN Code | Origin | Mass (t) | Default Cost | Actual Est. | Gross Savings | Penalty / t | Net ROI |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    if targets:
        for c in targets:
            lines.append(
                f"| {c.supplier_name} | `{c.cn_code_8}` | {c.country_of_origin} | "
                f"{c.total_mass_tonnes:,.2f} | €{c.default_cost_eur:,.2f} | €{c.estimated_actual_cost_eur:,.2f} | "
                f"€{c.gross_savings_eur:,.2f} | €{c.savings_per_tonne_eur:,.2f}/t | **€{c.net_roi_eur:,.2f}** |"
            )
    else:
        lines.append("| _None above hurdle_ | - | - | 0.00 | €0.00 | €0.00 | €0.00 | €0.00/t | €0.00 |")

    lines.extend(
        [
            "",
            "## Locked-to-Default SKUs (Negative ROI — Do Not Audit)",
            "",
            "| Supplier | CN Code | Origin | Mass (t) | Gross Savings | Hurdle | Net ROI | Disposition |",
            "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |",
        ]
    )
    if locked:
        for c in locked:
            lines.append(
                f"| {c.supplier_name} | `{c.cn_code_8}` | {c.country_of_origin} | "
                f"{c.total_mass_tonnes:,.2f} | €{c.gross_savings_eur:,.2f} | €{c.active_hurdle_eur:,.2f} | "
                f"€{c.net_roi_eur:,.2f} | LOCK_TO_DEFAULT |"
            )
    else:
        lines.append("| _None_ | - | - | 0.00 | €0.00 | €0.00 | €0.00 | - |")

    lines.extend(
        [
            "",
            "## Procurement Action Request",
            "1. Issue formal O3CI portal onboarding notice to all `PURSUE_O3CI_ACTUAL` suppliers with the per-tonne penalty figures above.",
            "2. Require EN 10204 3.1 Mill Test Certificates (fields `A01`, `A02`, `B02`, `B07`) on all trader-intermediated shipments to trace the physical producing installation.",
            "3. Incorporate CBAM verified-actual data delivery clauses into Q1/Q2 supply contracts or negotiate price adjustments equal to the default surcharge.",
        ]
    )
    return "\n".join(lines) + "\n"


def render_o3ci_preflight_checklist(
    clusters: list[ArbitrageClusterResult],
    reporting_year: int,
) -> str:
    """Generates an O3CI Pre-Flight Verification Checklist for above-breakeven clusters."""
    targets = [c for c in clusters if c.decision == ArbitrageDecision.PURSUE_O3CI_ACTUAL]
    lines = [
        f"# O3CI Operator Pre-Flight Verification Checklist ({reporting_year})",
        "",
        "Complete these steps **only** for clusters ranked `PURSUE_O3CI_ACTUAL`:",
        "",
    ]
    for idx, c in enumerate(targets, start=1):
        lines.append(
            f"- [ ] **Target {idx}: {c.supplier_name} (`{c.cn_code_8}`, {c.country_of_origin})** — "
            f"Est. Net ROI: €{c.net_roi_eur:,.2f} ({c.total_mass_tonnes:,.2f} t)"
        )
    if not targets:
        lines.append("- [x] No clusters exceed verification hurdle; remain on IR 2026/1740 defaults.")

    lines.extend(
        [
            "",
            "## Statutory Pre-Flight Gates",
            "1. [ ] **Physical Mill Provenance (EN 10204 3.1 / EN 10168)**: Run `cbam-compile trace-mtc` to extract producing works (`A01`/`A02`), heat/cast number (`B07`), and alloy grade (`B02`).",
            "2. [ ] **O3CI Portal Registration**: Confirm producing installation holds an active EU CBAM Operator Portal (O3CI) Installation ID and shares verified emission summary with Declarant EORI.",
            "3. [ ] **ISO 14065 / Reg. (EU) 2018/2067 Accredited Verifier**: Confirm verifier accreditation ID and `SATISFACTORY` verification opinion for reporting year.",
            "4. [ ] **Precursor & Boundary Audit (Reg. (EU) 2025/2083)**:",
            "   - Flag any EU ETS-covered steel/aluminium precursors for statutory zero-out.",
            "   - Verify whether standalone finishing installations operate `< 20 MW` thermal input (direct step exclusion).",
            "   - Confirm Annex II indirect-electricity exclusion (iron/steel/aluminium/fasteners) vs inclusion (cement/fertilisers).",
            "5. [ ] **Article 9 Foreign Carbon Price Evidence (IR 2026/2498)**: Collect paid carbon-price receipts and rebate attestations if origin participates in an eligible scheme.",
        ]
    )
    return "\n".join(lines) + "\n"
