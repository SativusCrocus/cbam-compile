"""Comprehensive pytest suite for cbam-compile."""

from __future__ import annotations

import csv
import json
import zipfile
from datetime import date
from pathlib import Path

import pytest
from lxml import etree

from cbam_compile.adapters.eu_cbam_annual_v1 import (
    EUAnnualCBAMAdapterV1,
    compute_treasury_quarterly_hedge,
    export_audit_zip,
    export_treasury_q_hedge_csv,
)
from cbam_compile.arbitrage import (
    evaluate_50t_cliff,
    render_landed_cost_disadvantage_memo,
    render_o3ci_preflight_checklist,
    run_pareto_arbitrage,
)
from cbam_compile.customs_ingest import (
    CLIFF_ELIGIBLE_PROCEDURES,
    classify_declarant_status,
    parse_customs_file,
    parse_xml_declaration,
    quarter_from_date,
)
from cbam_compile.math_engine import (
    calculate_cbam_obligation,
    get_cbam_factor,
    get_default_markup_pct,
)
from cbam_compile.models import (
    ArbitrageDecision,
    ArbitrageTriage,
    CalculationMode,
    CBAMRecordV1,
    CustomsEvent,
    CustomsProcedure,
    DeclarantInfo,
    InstallationProvenance,
    PrecursorInput,
)
from cbam_compile.mtc_tracer import MTCGateBlockedError, trace_mtc_document
from cbam_compile.rulepack import (
    OTHER_COUNTRIES_LABEL,
    RulepackIntegrityError,
    RulepackRepository,
    build_rulepack,
    verify_rulepack_sha256,
)

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


@pytest.fixture()
def rulepack(tmp_path: Path) -> RulepackRepository:
    db_path, _ = build_rulepack(tmp_path)
    return RulepackRepository(db_path, verify=True)


def _make_record(
    *,
    rulepack: RulepackRepository,
    mrn: str,
    cn_code_8: str,
    country_of_origin: str,
    net_mass_tonnes: float,
    declaration_date: date,
    procedure: CustomsProcedure = CustomsProcedure.RELEASE_FOR_FREE_CIRCULATION,
    supplier_name: str = "Test Supplier",
    mode: CalculationMode = CalculationMode.DEFAULT,
    actual_direct_see: float | None = None,
) -> CBAMRecordV1:
    scope = rulepack.lookup_cn_scope(cn_code_8)
    assert scope is not None
    quarter = quarter_from_date(declaration_date)
    is_exempt = rulepack.is_annex_iii_exempt(country_of_origin, declaration_date)
    counts_cliff = (procedure in CLIFF_ELIGIBLE_PROCEDURES) and (not is_exempt)

    res = calculate_cbam_obligation(
        rulepack=rulepack,
        cn_code_8=cn_code_8,
        country_of_origin=country_of_origin,
        net_mass_tonnes=net_mass_tonnes,
        reporting_year=declaration_date.year,
        quarter=quarter,
        declaration_date=declaration_date,
        mode=mode,
        actual_direct_see=actual_direct_see,
    )
    return CBAMRecordV1(
        record_id=f"{mrn}-001",
        ruleset_manifest=rulepack.get_manifest(),
        declarant=DeclarantInfo(
            eori="DEMO-EORI-000001",
            cbam_account_or_y_code="Y128",
            authorized_cbam_declarant_status=classify_declarant_status("Y128"),
        ),
        customs_event=CustomsEvent(
            mrn=mrn,
            item_number=1,
            declaration_date=declaration_date,
            reporting_year=declaration_date.year,
            quarter=quarter,
            cn_code_8=cn_code_8,
            sector=scope.sector,
            net_mass_tonnes=net_mass_tonnes,
            country_of_origin=country_of_origin,
            customs_procedure=procedure,
            supplier_name=supplier_name,
            source_format="BROKER_CSV",
            source_file_sha256="a" * 64,
            counts_toward_50t_cliff=counts_cliff,
            exempt_from_50t_threshold=scope.exempt_from_50t_threshold,
            is_annex_iii_exempt=is_exempt,
        ),
        arbitrage_triage=ArbitrageTriage(
            cluster_key=f"{supplier_name}|{cn_code_8}|{country_of_origin}",
            default_cost_eur=res.obligation.net_liability_eur,
            estimated_actual_cost_eur=res.obligation.net_liability_eur,
            gross_savings_eur=0.0,
            verification_hurdle_eur=5000.0,
            hurdle_mode="SHARED_O3CI",
            net_roi_eur=-5000.0,
            decision=ArbitrageDecision.LOCK_TO_DEFAULT,
        ),
        installation_and_provenance=InstallationProvenance(trader_name=supplier_name),
        emissions_and_verification=res.emissions,
        obligation_calculation=res.obligation,
    )


def test_rulepack_sha256_integrity_and_fallbacks(tmp_path: Path) -> None:
    db_path, digest = build_rulepack(tmp_path)
    assert verify_rulepack_sha256(db_path, digest) == digest

    repo = RulepackRepository(db_path, verify=True)

    # Blank / "-" entries fall back to "Other countries and territories"
    my_lookup = repo.lookup_default_emissions("73181595", "MY")
    assert my_lookup.used_other_countries_fallback is True
    assert my_lookup.resolved_country == OTHER_COUNTRIES_LABEL
    assert my_lookup.direct_see == pytest.approx(3.28)

    br_lookup = repo.lookup_default_emissions("72081000", "BR")
    assert br_lookup.used_other_countries_fallback is True
    assert br_lookup.direct_see == pytest.approx(2.56)

    # Jan 1 2027 Norway & Iceland Annex III shift
    assert repo.is_annex_iii_exempt("NO", date(2026, 12, 31)) is True
    assert repo.is_annex_iii_exempt("NO", date(2027, 1, 1)) is False
    assert repo.is_annex_iii_exempt("IS", date(2026, 6, 15)) is True
    assert repo.is_annex_iii_exempt("IS", date(2027, 1, 1)) is False
    assert repo.is_annex_iii_exempt("CH", date(2027, 6, 1)) is True

    # IR 2025/2548 2026 quarterly ETS prices
    assert repo.lookup_ets_price(2026, "Q1") == pytest.approx(75.36)
    assert repo.lookup_ets_price(2026, "Q2") == pytest.approx(75.28)
    assert repo.lookup_ets_price(2026, "Q3") == pytest.approx(82.32)

    # Tampering detection
    with pytest.raises(RulepackIntegrityError):
        verify_rulepack_sha256(db_path, "0" * 64)


def test_50_tonne_special_procedure_cliff_and_acd_warning(rulepack: RulepackRepository) -> None:
    records = [
        # 32.5t Release for free circulation -> counts
        _make_record(
            rulepack=rulepack,
            mrn="26DE000001",
            cn_code_8="73181595",
            country_of_origin="VN",
            net_mass_tonnes=32.5,
            declaration_date=date(2026, 2, 15),
            procedure=CustomsProcedure.RELEASE_FOR_FREE_CIRCULATION,
        ),
        # 45.0t Customs warehousing -> MUST NOT count
        _make_record(
            rulepack=rulepack,
            mrn="26DE000002",
            cn_code_8="72081000",
            country_of_origin="TR",
            net_mass_tonnes=45.0,
            declaration_date=date(2026, 2, 20),
            procedure=CustomsProcedure.CUSTOMS_WAREHOUSING,
        ),
        # 30.0t Transit -> MUST NOT count
        _make_record(
            rulepack=rulepack,
            mrn="26DE000003",
            cn_code_8="72081000",
            country_of_origin="TR",
            net_mass_tonnes=30.0,
            declaration_date=date(2026, 2, 25),
            procedure=CustomsProcedure.TRANSIT,
        ),
        # 10.0t Inward processing discharge -> counts (total = 42.5t < 50t, but high run-rate -> ACD warning)
        _make_record(
            rulepack=rulepack,
            mrn="26DE000004",
            cn_code_8="73181595",
            country_of_origin="VN",
            net_mass_tonnes=10.0,
            declaration_date=date(2026, 3, 1),
            procedure=CustomsProcedure.INWARD_PROCESSING_DISCHARGE,
        ),
        # 60.0t Norway in 2026 -> Annex III exempt, MUST NOT count
        _make_record(
            rulepack=rulepack,
            mrn="26DE000005",
            cn_code_8="76011000",
            country_of_origin="NO",
            net_mass_tonnes=60.0,
            declaration_date=date(2026, 3, 1),
            procedure=CustomsProcedure.RELEASE_FOR_FREE_CIRCULATION,
        ),
    ]

    status = evaluate_50t_cliff(records, reporting_year=2026, as_of_date=date(2026, 3, 1))
    assert status.ytd_eligible_mass_tonnes == pytest.approx(42.5)
    assert status.excluded_special_procedure_mass_tonnes == pytest.approx(75.0)
    assert status.annex_iii_exempt_mass_tonnes == pytest.approx(60.0)
    assert status.cliff_breached is False
    assert status.acd_early_warning is True
    assert status.recommended_y_code == "Y238"

    # Zero exemption for hydrogen (CN 28041000) even at 0.5 tonnes
    h2_records = [
        _make_record(
            rulepack=rulepack,
            mrn="26DE000006",
            cn_code_8="28041000",
            country_of_origin="MA",
            net_mass_tonnes=0.5,
            declaration_date=date(2026, 1, 15),
            procedure=CustomsProcedure.RELEASE_FOR_FREE_CIRCULATION,
        )
    ]
    h2_status = evaluate_50t_cliff(h2_records, reporting_year=2026)
    assert h2_status.cliff_breached is True
    assert h2_status.breach_reason == "ELECTRICITY_OR_HYDROGEN_ZERO_EXEMPTION"
    assert h2_status.recommended_y_code == "Y128"


def test_vn_fastener_arbitrage_and_uae_aluminium_lock_to_default(rulepack: RulepackRepository) -> None:
    o3ci_payload = json.loads((FIXTURES_DIR / "sample_o3ci_summary.json").read_text(encoding="utf-8"))
    o3ci_map = {
        f"{x['supplier_name']}|{x['cn_code_8']}|{x['country_of_origin']}": x
        for x in o3ci_payload["installations"]
    }

    records = [
        # 350t Vietnamese CN 73181595 fasteners -> high default penalty vs O3CI actual -> PURSUE_O3CI_ACTUAL
        _make_record(
            rulepack=rulepack,
            mrn="26DE100001",
            cn_code_8="73181595",
            country_of_origin="VN",
            net_mass_tonnes=350.0,
            declaration_date=date(2026, 4, 10),
            supplier_name="Demo VN Supplier A",
        ),
        # 48t UAE CN 76011000 aluminium -> indirect excluded (Annex II), small direct delta -> LOCK_TO_DEFAULT
        _make_record(
            rulepack=rulepack,
            mrn="26DE100002",
            cn_code_8="76011000",
            country_of_origin="AE",
            net_mass_tonnes=48.0,
            declaration_date=date(2026, 5, 9),
            supplier_name="Demo AE Supplier C",
        ),
    ]

    clusters = run_pareto_arbitrage(
        records=records,
        rulepack=rulepack,
        o3ci_summaries=o3ci_map,
        solo_hurdle_eur=20_000.0,
        shared_o3ci_hurdle_eur=5_000.0,
        hurdle_mode="SHARED_O3CI",
    )
    by_cn = {c.cn_code_8: c for c in clusters}

    vn = by_cn["73181595"]
    assert vn.decision == ArbitrageDecision.PURSUE_O3CI_ACTUAL
    assert vn.gross_savings_eur > 50_000.0
    assert vn.solo_net_roi_eur > 30_000.0
    assert vn.shared_o3ci_net_roi_eur > 45_000.0

    ae = by_cn["76011000"]
    assert ae.decision == ArbitrageDecision.LOCK_TO_DEFAULT
    assert ae.net_roi_eur < 0.0
    assert ae.mtc_trace_eligible is False

    # Memo & Checklist generation
    memo = render_landed_cost_disadvantage_memo(clusters, "DEMO-EORI-000001", 2026)
    assert "Demo VN Supplier A" in memo
    assert "LOCK_TO_DEFAULT" in memo
    checklist = render_o3ci_preflight_checklist(clusters, 2026)
    assert "O3CI Operator Pre-Flight Verification Checklist" in checklist

    # Gated MTC tracer allows VN (PURSUE_O3CI_ACTUAL) and blocks UAE (LOCK_TO_DEFAULT)
    mtc_path = FIXTURES_DIR / "sample_trader_mtc_3_1.txt"
    prov = trace_mtc_document(mtc_path, arbitrage_decision=vn.decision)
    assert prov.works_name == "Demo VN Manufacturing Works"
    assert prov.heat_cast_number_b07 == "DEMO-HEAT-001"
    assert "35CrMo4" in (prov.alloy_grade_b02 or "")
    assert "C71(C)" in prov.chemical_composition_c71_c92

    with pytest.raises(MTCGateBlockedError):
        trace_mtc_document(mtc_path, arbitrage_decision=ae.decision)


def test_mixed_precursor_eu_ets_zero_out_and_lt_20mw_exclusion(rulepack: RulepackRepository) -> None:
    """Verifies Reg. 2025/2083 EU ETS precursor zero-out, mixed precursor averaging, and <20 MW exclusion."""
    precursors = [
        # 0.60 t/t EU ETS hot-rolled steel coil -> zeroed out under Reg. 2025/2083
        PrecursorInput(
            cn_code_8="72081000",
            country_of_origin="DE",
            mass_consumption_ratio=0.60,
            mode="ACTUAL",
            actual_direct_see=1.80,
            origin_in_eu_ets=True,
        ),
        # 0.45 t/t Turkish HRC on DEFAULT mode (1.95 * 1.10 in 2026 = 2.145 * 0.45 = 0.96525)
        PrecursorInput(
            cn_code_8="72081000",
            country_of_origin="TR",
            mass_consumption_ratio=0.45,
            mode="DEFAULT",
            origin_in_eu_ets=False,
        ),
    ]

    # Standalone finishing <20 MW zeroes out the 0.35 tCO2/t direct process step
    res_lt20 = calculate_cbam_obligation(
        rulepack=rulepack,
        cn_code_8="73181595",
        country_of_origin="VN",
        net_mass_tonnes=100.0,
        reporting_year=2026,
        quarter="Q1",
        declaration_date=date(2026, 2, 10),
        mode=CalculationMode.MIXED,
        actual_direct_see=0.35,
        precursors=precursors,
        standalone_finishing_lt_20mw=True,
    )
    # Only the TR precursor (0.45 * 1.95 * 1.10 = 0.96525) remains; EU ETS precursor = 0; <20MW step = 0
    assert res_lt20.obligation.specific_embedded_emissions_after_markup == pytest.approx(0.96525, rel=1e-4)
    # 0.96525 - (0.975 * 1.480) = negative -> floored at 0.0
    assert res_lt20.obligation.net_chargeable_emissions_per_t == pytest.approx(0.0)

    # Without <20 MW exclusion, step direct (0.85) is included
    res_full = calculate_cbam_obligation(
        rulepack=rulepack,
        cn_code_8="73181595",
        country_of_origin="VN",
        net_mass_tonnes=100.0,
        reporting_year=2026,
        quarter="Q1",
        declaration_date=date(2026, 2, 10),
        mode=CalculationMode.MIXED,
        actual_direct_see=0.85,
        precursors=precursors,
        standalone_finishing_lt_20mw=False,
    )
    expected_see = 0.85 + (0.45 * 1.95 * 1.10)
    assert res_full.obligation.specific_embedded_emissions_after_markup == pytest.approx(expected_see, rel=1e-4)
    expected_net_per_t = expected_see - (0.975 * 1.480)
    assert res_full.obligation.net_chargeable_emissions_per_t == pytest.approx(expected_net_per_t, rel=1e-4)


def test_annex_ii_indirect_exclusion_fertiliser_markup_and_art9_credit(rulepack: RulepackRepository) -> None:
    # Fertiliser (+1% markup across years, Annex II includes indirect electricity)
    assert get_default_markup_pct(2026, is_fertiliser=True) == pytest.approx(0.01)
    assert get_default_markup_pct(2028, is_fertiliser=True) == pytest.approx(0.01)
    assert get_default_markup_pct(2026, is_fertiliser=False) == pytest.approx(0.10)
    assert get_default_markup_pct(2027, is_fertiliser=False) == pytest.approx(0.20)
    assert get_default_markup_pct(2028, is_fertiliser=False) == pytest.approx(0.30)
    assert get_cbam_factor(2026) == pytest.approx(0.975)
    assert get_cbam_factor(2034) == pytest.approx(0.0)

    fert = calculate_cbam_obligation(
        rulepack=rulepack,
        cn_code_8="31021010",
        country_of_origin="EG",
        net_mass_tonnes=100.0,
        reporting_year=2026,
        quarter="Q1",
        declaration_date=date(2026, 3, 10),
        mode=CalculationMode.DEFAULT,
    )
    assert fert.emissions.indirect_excluded_annex_ii is False
    # EG Urea: (1.62 + 0.18) * 1.01 = 1.818
    assert fert.obligation.specific_embedded_emissions_after_markup == pytest.approx(1.818, rel=1e-4)

    # Article 9 UK ETS foreign carbon price credit for GB steel (CN 72081000)
    gb_steel = calculate_cbam_obligation(
        rulepack=rulepack,
        cn_code_8="72081000",
        country_of_origin="GB",
        net_mass_tonnes=100.0,
        reporting_year=2026,
        quarter="Q1",
        declaration_date=date(2026, 3, 10),
        mode=CalculationMode.DEFAULT,
    )
    assert gb_steel.emissions.indirect_excluded_annex_ii is True
    assert gb_steel.emissions.foreign_carbon_scheme_code == "UK_ETS"
    assert gb_steel.obligation.foreign_carbon_credit_certificates > 0.0
    assert gb_steel.obligation.certificates_net_payable < gb_steel.obligation.certificates_gross


def test_q1_2027_50pct_quarterly_treasury_hedge_and_audit_zip(
    rulepack: RulepackRepository, tmp_path: Path
) -> None:
    records_2027 = [
        _make_record(
            rulepack=rulepack,
            mrn="27DE000001",
            cn_code_8="73181595",
            country_of_origin="VN",
            net_mass_tonnes=100.0,
            declaration_date=date(2027, 2, 10),
            supplier_name="Demo VN Supplier A",
        ),
        _make_record(
            rulepack=rulepack,
            mrn="27DE000002",
            cn_code_8="73181595",
            country_of_origin="VN",
            net_mass_tonnes=100.0,
            declaration_date=date(2027, 5, 10),
            supplier_name="Demo VN Supplier A",
        ),
    ]

    hedge_rows = compute_treasury_quarterly_hedge(records_2027, rulepack, hedge_ratio=0.50)
    q1 = next(r for r in hedge_rows if r.reporting_year == 2027 and r.quarter == "Q1")
    q2 = next(r for r in hedge_rows if r.reporting_year == 2027 and r.quarter == "Q2")

    assert q1.mandatory_hedge_ratio == pytest.approx(0.50)
    assert q1.required_quarter_end_certificates == pytest.approx(q1.cumulative_ytd_net_certificates * 0.50)
    assert q2.cumulative_ytd_net_certificates == pytest.approx(
        q1.quarterly_net_certificates + q2.quarterly_net_certificates
    )
    assert q2.required_quarter_end_certificates == pytest.approx(q2.cumulative_ytd_net_certificates * 0.50)
    assert q2.incremental_certificates_to_buy == pytest.approx(
        q2.required_quarter_end_certificates - q1.required_quarter_end_certificates
    )

    csv_path, _ = export_treasury_q_hedge_csv(records_2027, rulepack, tmp_path / "treasury_q_hedge.csv")
    with csv_path.open("r", encoding="utf-8") as f:
        parsed = list(csv.DictReader(f))
    assert len(parsed) == 4

    # Audit ZIP with 4-year post-declaration retention & XML parsing check
    cliff = evaluate_50t_cliff(records_2027, reporting_year=2027)
    clusters = run_pareto_arbitrage(records=records_2027, rulepack=rulepack)
    zip_path, zip_sha = export_audit_zip(
        records=records_2027,
        rulepack=rulepack,
        arbitrage_clusters=clusters,
        cliff_status=cliff,
        declarant_eori="DEMO-EORI-000001",
        reporting_year=2027,
        output_dir=tmp_path,
    )
    assert zip_path.name == "cbam_audit_2027_DEMO-EORI-000001.zip"
    assert len(zip_sha) == 64

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
        assert "audit_manifest.json" in names
        assert "cbam_annual_declaration_2027.xml" in names
        assert "treasury_q_hedge.csv" in names
        manifest = json.loads(zf.read("audit_manifest.json"))
        assert manifest["retention_period_years"] == 4
        assert manifest["declaration_deadline"] == "2028-09-30"
        assert manifest["retention_until"] == "2032-12-31"
        xml_root = etree.fromstring(zf.read("cbam_annual_declaration_2027.xml"))
        assert xml_root.tag.endswith("CBAMAnnualDeclaration")


def test_multi_format_customs_ingest_fixtures(tmp_path: Path) -> None:
    atlas_lines = parse_customs_file(FIXTURES_DIR / "sample_atlas_h1.xml")
    assert len(atlas_lines) == 3
    assert atlas_lines[0].source_format == "ATLAS_XML"
    assert atlas_lines[0].net_mass_tonnes == pytest.approx(32.5)
    assert atlas_lines[1].customs_procedure == CustomsProcedure.CUSTOMS_WAREHOUSING
    assert atlas_lines[2].customs_procedure == CustomsProcedure.INWARD_PROCESSING_DISCHARGE

    csv_lines = parse_customs_file(FIXTURES_DIR / "sample_broker_imports.csv")
    assert len(csv_lines) == 5
    assert csv_lines[0].source_format == "BROKER_CSV"

    # Spanish DUA text format
    dua_file = tmp_path / "sample.dua"
    dua_file.write_text(
        "EORI=DEMO-EORI-ES-01|Y_CODE=Y128|PARTIDA_CN=73181595|MASA_NETA_KG=18500|"
        "PAIS_ORIGEN=VN|FECHA_ADMISION=2026-04-02|REGIMEN=40|NUMERO_DUA=26ES004601001234R1|EXPORTADOR=Demo VN Supplier A\n",
        encoding="utf-8",
    )
    dua_lines = parse_customs_file(dua_file)
    assert len(dua_lines) == 1
    assert dua_lines[0].source_format == "SPANISH_DUA"
    assert dua_lines[0].net_mass_tonnes == pytest.approx(18.5)


def test_customs_xml_requires_self_contained_document(tmp_path: Path) -> None:
    declaration = tmp_path / "declaration.xml"
    declaration.write_text("<!DOCTYPE Declaration><Declaration/>", encoding="utf-8")
    with pytest.raises(ValueError, match="must not contain a document type declaration"):
        parse_xml_declaration(declaration)
