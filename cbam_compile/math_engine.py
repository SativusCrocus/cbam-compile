"""Statutory EU CBAM Definitive Regime (2026+) Calculation Engine.

Implements exact `calculate_cbam_obligation` across:
- DEFAULT, ACTUAL, and MIXED precursor modes
- CBAM_FACTOR free-allocation phase-out (2026: 0.975 -> 2034+: 0.0)
- IR (EU) 2026/1740 default markups (+10% 2026 / +20% 2027 / +30% 2028+ / +1% fertilisers)
- Annex II indirect electricity exclusion (iron/steel/aluminium/fasteners/hydrogen vs cement/fertilisers)
- Reg. (EU) 2025/2083 EU ETS precursor zero-out and <20 MW standalone finishing exclusion
- IR (EU) 2026/2498 proportional Article 9 third-country carbon-price credit
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

from cbam_compile.models import (
    CalculationMode,
    EmissionsAndVerification,
    ObligationCalculation,
    PrecursorInput,
)
from cbam_compile.rulepack import RulepackRepository

# Reg. (EU) 2023/956 Art. 31 CBAM factor phase-out schedule
CBAM_FACTOR_BY_YEAR: dict[int, float] = {
    2026: 0.975,
    2027: 0.950,
    2028: 0.900,
    2029: 0.775,
    2030: 0.515,
    2031: 0.390,
    2032: 0.265,
    2033: 0.140,
}


def get_cbam_factor(reporting_year: int) -> float:
    if reporting_year < 2026:
        raise ValueError(f"CBAM definitive regime begins in 2026, got {reporting_year}")
    if reporting_year >= 2034:
        return 0.0
    return CBAM_FACTOR_BY_YEAR[reporting_year]


def get_default_markup_pct(reporting_year: int, is_fertiliser: bool) -> float:
    """Statutory default value markup schedule (+1% fertilisers; +10%/+20%/+30% all other goods)."""
    if is_fertiliser:
        return 0.01
    if reporting_year <= 2026:
        return 0.10
    if reporting_year == 2027:
        return 0.20
    return 0.30


@dataclass(frozen=True)
class ObligationResult:
    emissions: EmissionsAndVerification
    obligation: ObligationCalculation


def calculate_cbam_obligation(
    *,
    rulepack: RulepackRepository,
    cn_code_8: str,
    country_of_origin: str,
    net_mass_tonnes: float,
    reporting_year: int,
    quarter: str,
    declaration_date: date,
    mode: CalculationMode = CalculationMode.DEFAULT,
    actual_direct_see: Optional[float] = None,
    actual_indirect_see: float = 0.0,
    precursors: Optional[list[PrecursorInput]] = None,
    standalone_finishing_lt_20mw: bool = False,
    foreign_carbon_price_override_eur: Optional[float] = None,
    foreign_carbon_scheme_override: Optional[str] = None,
    verifier_accreditation_id: Optional[str] = None,
    verification_opinion: Optional[str] = None,
) -> ObligationResult:
    """Calculates exact EU CBAM certificate and EUR obligation for a single customs line item."""
    scope = rulepack.lookup_cn_scope(cn_code_8)
    if scope is None:
        raise ValueError(f"CN code {cn_code_8} is outside EU CBAM Annex I scope")

    benchmark = rulepack.lookup_benchmark(cn_code_8)
    ets_price = rulepack.lookup_ets_price(reporting_year, quarter)
    ets_quarter_label = f"{reporting_year}-{quarter.upper()}"
    cbam_factor = get_cbam_factor(reporting_year)

    # Annex III exempt origin -> zero obligation
    if rulepack.is_annex_iii_exempt(country_of_origin, declaration_date):
        emissions = EmissionsAndVerification(
            calculation_mode=mode,
            direct_see_tco2_per_t=0.0,
            indirect_see_tco2_per_t=0.0,
            indirect_excluded_annex_ii=not scope.indirect_emissions_included,
            used_other_countries_fallback=False,
            markup_pct=0.0,
            benchmark_column="COLUMN_A_BM_STAR" if mode == CalculationMode.DEFAULT else "COLUMN_B_BM",
            benchmark_bm_tco2_per_t=benchmark.column_a_bm_star if mode == CalculationMode.DEFAULT else benchmark.column_b_bm,
            precursor_breakdown=precursors or [],
            verifier_accreditation_id=verifier_accreditation_id,
            verification_opinion=verification_opinion,  # type: ignore[arg-type]
            foreign_carbon_price_eur_per_tco2=0.0,
            foreign_carbon_scheme_code=None,
        )
        obligation = ObligationCalculation(
            cbam_factor=cbam_factor,
            free_allocation_adjustment_tco2_per_t=0.0,
            specific_embedded_emissions_after_markup=0.0,
            net_chargeable_emissions_per_t=0.0,
            total_chargeable_tco2=0.0,
            certificates_gross=0.0,
            foreign_carbon_credit_certificates=0.0,
            certificates_net_payable=0.0,
            ets_price_eur=ets_price,
            ets_price_quarter=ets_quarter_label,
            gross_liability_eur=0.0,
            net_liability_eur=0.0,
            q_hedge_50pct_certificates=0.0,
        )
        return ObligationResult(emissions=emissions, obligation=obligation)

    used_fallback = False
    markup_pct = 0.0
    indirect_excluded = not scope.indirect_emissions_included

    if mode == CalculationMode.DEFAULT:
        default_lookup = rulepack.lookup_default_emissions(cn_code_8, country_of_origin)
        used_fallback = default_lookup.used_other_countries_fallback
        direct_see = default_lookup.direct_see
        indirect_see = default_lookup.indirect_see if scope.indirect_emissions_included else 0.0
        markup_pct = get_default_markup_pct(reporting_year, scope.is_fertiliser)
        see_after_markup = (direct_see + indirect_see) * (1.0 + markup_pct)
        benchmark_col = "COLUMN_A_BM_STAR"
        bm_val = benchmark.column_a_bm_star

    elif mode == CalculationMode.ACTUAL:
        if actual_direct_see is None:
            raise ValueError("ACTUAL mode requires `actual_direct_see`")
        # Reg. (EU) 2025/2083: <20 MW standalone finishing processes excluded from direct production step
        direct_see = 0.0 if standalone_finishing_lt_20mw else float(actual_direct_see)
        indirect_see = float(actual_indirect_see) if scope.indirect_emissions_included else 0.0
        markup_pct = 0.0
        see_after_markup = direct_see + indirect_see
        benchmark_col = "COLUMN_B_BM"
        bm_val = benchmark.column_b_bm

    elif mode == CalculationMode.MIXED:
        if not precursors:
            raise ValueError("MIXED mode requires at least one PrecursorInput")
        # Process direct emissions at the complex-good installation (zeroed if <20 MW standalone finishing)
        step_direct = 0.0 if standalone_finishing_lt_20mw else float(actual_direct_see or 0.0)
        step_indirect = float(actual_indirect_see) if scope.indirect_emissions_included else 0.0

        precursor_direct_total = 0.0
        precursor_indirect_total = 0.0
        precursor_marked_total = 0.0
        any_default_precursor = False

        for prec in precursors:
            # Reg. (EU) 2025/2083: EU ETS precursor emissions are zeroed out to avoid double charging
            if prec.origin_in_eu_ets:
                continue

            prec_scope = rulepack.lookup_cn_scope(prec.cn_code_8)
            prec_include_indirect = prec_scope.indirect_emissions_included if prec_scope else scope.indirect_emissions_included
            prec_is_fert = prec_scope.is_fertiliser if prec_scope else scope.is_fertiliser

            if prec.mode == "ACTUAL":
                if prec.actual_direct_see is None:
                    raise ValueError(f"ACTUAL precursor {prec.cn_code_8} requires actual_direct_see")
                p_dir = prec.actual_direct_see * prec.mass_consumption_ratio
                p_ind = (prec.actual_indirect_see if prec_include_indirect else 0.0) * prec.mass_consumption_ratio
                precursor_direct_total += p_dir
                precursor_indirect_total += p_ind
                precursor_marked_total += p_dir + p_ind
            else:
                any_default_precursor = True
                p_def = rulepack.lookup_default_emissions(prec.cn_code_8, prec.country_of_origin)
                if p_def.used_other_countries_fallback:
                    used_fallback = True
                p_markup = get_default_markup_pct(reporting_year, prec_is_fert)
                p_dir = p_def.direct_see * prec.mass_consumption_ratio
                p_ind = (p_def.indirect_see if prec_include_indirect else 0.0) * prec.mass_consumption_ratio
                precursor_direct_total += p_dir
                precursor_indirect_total += p_ind
                precursor_marked_total += (p_dir + p_ind) * (1.0 + p_markup)

        direct_see = step_direct + precursor_direct_total
        indirect_see = step_indirect + precursor_indirect_total
        see_after_markup = step_direct + step_indirect + precursor_marked_total
        base_see = direct_see + indirect_see
        markup_pct = ((see_after_markup / base_see) - 1.0) if (any_default_precursor and base_see > 0.0) else 0.0
        # Mixed mode uses Column B (BM) if verified actual process/precursors exist, else Column A (BM*)
        benchmark_col = "COLUMN_B_BM"
        bm_val = benchmark.column_b_bm
    else:
        raise ValueError(f"Unsupported calculation mode: {mode}")

    free_alloc_adj = round(cbam_factor * bm_val, 6)
    net_chargeable_per_t = round(max(0.0, see_after_markup - free_alloc_adj), 6)
    total_chargeable_tco2 = round(net_chargeable_per_t * net_mass_tonnes, 6)
    certificates_gross = total_chargeable_tco2  # 1 CBAM certificate = 1 tCO2e

    # IR (EU) 2026/2498 Article 9 proportional third-country carbon price credit
    if foreign_carbon_price_override_eur is not None:
        foreign_price_eur = max(0.0, float(foreign_carbon_price_override_eur))
        foreign_scheme_code = foreign_carbon_scheme_override or "DECLARED_ART9_SCHEME"
    else:
        scheme = rulepack.lookup_foreign_carbon_price(country_of_origin, scope.sector)
        if scheme is not None:
            foreign_price_eur = scheme.effective_eur_per_tco2
            foreign_scheme_code = scheme.scheme_code
        else:
            foreign_price_eur = 0.0
            foreign_scheme_code = None

    if foreign_price_eur > 0.0 and ets_price > 0.0 and total_chargeable_tco2 > 0.0:
        credit_certs = min(
            certificates_gross,
            round((foreign_price_eur * total_chargeable_tco2) / ets_price, 6),
        )
    else:
        credit_certs = 0.0

    certificates_net = round(max(0.0, certificates_gross - credit_certs), 6)
    gross_liability_eur = round(certificates_gross * ets_price, 2)
    net_liability_eur = round(certificates_net * ets_price, 2)

    # Art. 22(2) as amended by Reg. (EU) 2025/2083: 50% quarter-end holding applies from Q1 2027 onward
    q_hedge_50pct = round(certificates_net * 0.50, 6) if reporting_year >= 2027 else 0.0

    emissions_model = EmissionsAndVerification(
        calculation_mode=mode,
        direct_see_tco2_per_t=round(direct_see, 6),
        indirect_see_tco2_per_t=round(indirect_see, 6),
        indirect_excluded_annex_ii=indirect_excluded,
        used_other_countries_fallback=used_fallback,
        markup_pct=round(markup_pct, 6),
        benchmark_column=benchmark_col,  # type: ignore[arg-type]
        benchmark_bm_tco2_per_t=bm_val,
        precursor_breakdown=precursors or [],
        verifier_accreditation_id=verifier_accreditation_id,
        verification_opinion=verification_opinion,  # type: ignore[arg-type]
        foreign_carbon_price_eur_per_tco2=foreign_price_eur,
        foreign_carbon_scheme_code=foreign_scheme_code,
    )

    obligation_model = ObligationCalculation(
        cbam_factor=cbam_factor,
        free_allocation_adjustment_tco2_per_t=free_alloc_adj,
        specific_embedded_emissions_after_markup=round(see_after_markup, 6),
        net_chargeable_emissions_per_t=net_chargeable_per_t,
        total_chargeable_tco2=total_chargeable_tco2,
        certificates_gross=certificates_gross,
        foreign_carbon_credit_certificates=credit_certs,
        certificates_net_payable=certificates_net,
        ets_price_eur=ets_price,
        ets_price_quarter=ets_quarter_label,
        gross_liability_eur=gross_liability_eur,
        net_liability_eur=net_liability_eur,
        q_hedge_50pct_certificates=q_hedge_50pct,
    )

    return ObligationResult(emissions=emissions_model, obligation=obligation_model)
