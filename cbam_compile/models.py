"""Strict Pydantic v2 intermediate representation (cbam_record_v1.json).

Links all six statutory evidence layers plus the cryptographic ruleset manifest:
1. ruleset_manifest
2. declarant
3. customs_event
4. arbitrage_triage
5. installation_and_provenance
6. emissions_and_verification
7. obligation_calculation
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CustomsProcedure(str, Enum):
    """UCC customs procedure classifications governing CBAM 50t cliff inclusion."""

    RELEASE_FOR_FREE_CIRCULATION = "RELEASE_FOR_FREE_CIRCULATION"
    INWARD_PROCESSING_DISCHARGE = "INWARD_PROCESSING_DISCHARGE"
    INWARD_PROCESSING_ENTRY = "INWARD_PROCESSING_ENTRY"
    CUSTOMS_WAREHOUSING = "CUSTOMS_WAREHOUSING"
    TRANSIT = "TRANSIT"
    TEMPORARY_ADMISSION = "TEMPORARY_ADMISSION"
    RE_EXPORT = "RE_EXPORT"


class CalculationMode(str, Enum):
    DEFAULT = "DEFAULT"
    ACTUAL = "ACTUAL"
    MIXED = "MIXED"


class ArbitrageDecision(str, Enum):
    PURSUE_O3CI_ACTUAL = "PURSUE_O3CI_ACTUAL"
    LOCK_TO_DEFAULT = "LOCK_TO_DEFAULT"
    EXEMPT_OR_OUT_OF_SCOPE = "EXEMPT_OR_OUT_OF_SCOPE"


class RulesetManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ruleset_version: str = Field(default="2026.12")
    rulepack_filename: str = Field(default="eu-cbam-rules-v2026.12.sqlite")
    sqlite_sha256: str = Field(min_length=64, max_length=64)
    built_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    regulations_referenced: list[str] = Field(
        default_factory=lambda: [
            "Reg. (EU) 2023/956",
            "Reg. (EU) 2025/2083",
            "IR (EU) 2025/2548",
            "IR (EU) 2025/2619",
            "IR (EU) 2025/2620",
            "IR (EU) 2026/1740",
            "IR (EU) 2026/2498",
        ]
    )


class DeclarantInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eori: str = Field(min_length=5, max_length=32)
    company_name: str = Field(default="EU Importer GmbH")
    cbam_account_or_y_code: str = Field(min_length=2, max_length=64)
    authorized_cbam_declarant_status: Literal[
        "AUTHORIZED_Y128", "DE_MINIMIS_Y137", "PENDING_Y238", "ACCOUNT_REGISTERED", "UNVERIFIED"
    ] = "UNVERIFIED"

    @field_validator("eori")
    @classmethod
    def normalize_eori(cls, value: str) -> str:
        return value.strip().upper()


class CustomsEvent(BaseModel):
    """Normalized IR (EU) 2025/2619 Art. 2 customs declaration line item."""

    model_config = ConfigDict(extra="forbid")

    mrn: str = Field(min_length=6, max_length=32)
    item_number: int = Field(default=1, ge=1)
    declaration_date: date
    reporting_year: int = Field(ge=2026, le=2050)
    quarter: Literal["Q1", "Q2", "Q3", "Q4"]
    cn_code_8: str = Field(pattern=r"^\d{8}$")
    sector: str
    net_mass_tonnes: float = Field(gt=0.0)
    country_of_origin: str = Field(min_length=2, max_length=12)
    customs_procedure: CustomsProcedure
    supplier_name: str = Field(default="UNKNOWN_SUPPLIER")
    source_format: Literal["UCC_H1_XML", "ATLAS_XML", "SPANISH_DUA", "BROKER_CSV"]
    source_file_sha256: str = Field(min_length=64, max_length=64)
    counts_toward_50t_cliff: bool
    exempt_from_50t_threshold: bool = False
    is_annex_iii_exempt: bool = False

    @field_validator("country_of_origin")
    @classmethod
    def normalize_country(cls, value: str) -> str:
        return value.strip().upper()


class ArbitrageTriage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cluster_key: str
    default_cost_eur: float = Field(ge=0.0)
    estimated_actual_cost_eur: float = Field(ge=0.0)
    gross_savings_eur: float
    verification_hurdle_eur: float = Field(ge=0.0)
    hurdle_mode: Literal["SOLO_VERIFICATION", "SHARED_O3CI"]
    net_roi_eur: float
    decision: ArbitrageDecision
    mtc_trace_triggered: bool = False


class InstallationProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trader_name: Optional[str] = None
    works_name: Optional[str] = None
    works_address: Optional[str] = None
    heat_cast_number_b07: Optional[str] = None
    alloy_grade_b02: Optional[str] = None
    chemical_composition_c71_c92: dict[str, str] = Field(default_factory=dict)
    o3ci_installation_id: Optional[str] = None
    operator_country: Optional[str] = None
    standalone_finishing_lt_20mw: bool = False
    mtc_evidence_sha256: Optional[str] = None
    extraction_engine: Optional[Literal["LOCAL_REGEX", "DOCLING", "GEMINI_FLASH_LITE"]] = None


class PrecursorInput(BaseModel):
    """Precursor contribution for MIXED or ACTUAL complex-goods calculations."""

    model_config = ConfigDict(extra="forbid")

    cn_code_8: str = Field(pattern=r"^\d{8}$")
    country_of_origin: str = Field(min_length=2, max_length=12)
    mass_consumption_ratio: float = Field(gt=0.0, description="Tonnes precursor per tonne complex good")
    mode: Literal["ACTUAL", "DEFAULT"] = "DEFAULT"
    actual_direct_see: Optional[float] = Field(default=None, ge=0.0)
    actual_indirect_see: float = Field(default=0.0, ge=0.0)
    origin_in_eu_ets: bool = Field(
        default=False,
        description="Reg. (EU) 2025/2083: EU ETS precursor emissions zeroed out to prevent double counting",
    )


class EmissionsAndVerification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    calculation_mode: CalculationMode
    direct_see_tco2_per_t: float = Field(ge=0.0)
    indirect_see_tco2_per_t: float = Field(ge=0.0)
    indirect_excluded_annex_ii: bool
    used_other_countries_fallback: bool = False
    markup_pct: float = Field(ge=0.0)
    benchmark_column: Literal["COLUMN_A_BM_STAR", "COLUMN_B_BM"]
    benchmark_bm_tco2_per_t: float = Field(ge=0.0)
    precursor_breakdown: list[PrecursorInput] = Field(default_factory=list)
    verifier_accreditation_id: Optional[str] = None
    verification_opinion: Optional[Literal["SATISFACTORY", "SATISFACTORY_WITH_COMMENTS", "UNSATISFACTORY"]] = None
    foreign_carbon_price_eur_per_tco2: float = Field(default=0.0, ge=0.0)
    foreign_carbon_scheme_code: Optional[str] = None


class ObligationCalculation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cbam_factor: float = Field(ge=0.0, le=1.0)
    free_allocation_adjustment_tco2_per_t: float = Field(ge=0.0)
    specific_embedded_emissions_after_markup: float = Field(ge=0.0)
    net_chargeable_emissions_per_t: float = Field(ge=0.0)
    total_chargeable_tco2: float = Field(ge=0.0)
    certificates_gross: float = Field(ge=0.0)
    foreign_carbon_credit_certificates: float = Field(ge=0.0)
    certificates_net_payable: float = Field(ge=0.0)
    ets_price_eur: float = Field(ge=0.0)
    ets_price_quarter: str
    gross_liability_eur: float = Field(ge=0.0)
    net_liability_eur: float = Field(ge=0.0)
    q_hedge_50pct_certificates: float = Field(ge=0.0)


class CBAMRecordV1(BaseModel):
    """Canonical cbam_record_v1.json linking all 6 statutory evidence layers."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["cbam_record_v1"] = "cbam_record_v1"
    record_id: str
    compiled_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    ruleset_manifest: RulesetManifest
    declarant: DeclarantInfo
    customs_event: CustomsEvent
    arbitrage_triage: ArbitrageTriage
    installation_and_provenance: InstallationProvenance
    emissions_and_verification: EmissionsAndVerification
    obligation_calculation: ObligationCalculation
