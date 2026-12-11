"""EU CBAM Definitive Regime (2026+) Rulepack Builder & SHA-256 Verifier.

Builds and verifies `eu-cbam-rules-v2026.12.sqlite` containing:
- Annex I CN 8-digit scope & Annex II indirect-emissions rules
- Annex III exempt origins with the January 1, 2027 Norway/Iceland shift
- IR (EU) 2026/1740 country/CN default values + "Other countries and territories" fallback
- IR (EU) 2025/2620 Column A (BM*) and Column B (BM) free-allocation benchmarks
- IR (EU) 2025/2548 2026 quarterly EU ETS certificate reference prices (€75.36 / €75.28 / €82.32)
- IR (EU) 2026/2498 Article 9 third-country carbon price schemes
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

from cbam_compile import __ruleset_version__
from cbam_compile.models import RulesetManifest

RULEPACK_FILENAME = f"eu-cbam-rules-v{__ruleset_version__}.sqlite"
OTHER_COUNTRIES_CODE = "OTHER"
OTHER_COUNTRIES_LABEL = "Other countries and territories"


class RulepackIntegrityError(RuntimeError):
    """Raised when the SQLite rulepack fails SHA-256 verification."""


@dataclass(frozen=True)
class CNScopeEntry:
    cn_code_8: str
    description: str
    sector: str
    indirect_emissions_included: bool
    is_fertiliser: bool
    exempt_from_50t_threshold: bool


@dataclass(frozen=True)
class DefaultEmissionLookup:
    cn_code_8: str
    requested_country: str
    resolved_country: str
    direct_see: float
    indirect_see: float
    used_other_countries_fallback: bool


@dataclass(frozen=True)
class BenchmarkEntry:
    cn_code_8: str
    column_a_bm_star: float
    column_b_bm: float


@dataclass(frozen=True)
class ForeignCarbonScheme:
    country_code: str
    scheme_code: str
    scheme_name: str
    effective_eur_per_tco2: float
    eligible_sectors: tuple[str, ...]


ANNEX_I_CN_DATA: list[tuple[str, str, str, int, int, int]] = [
    ("73181595", "Threaded iron or steel screws and bolts (fasteners)", "iron_steel", 0, 0, 0),
    ("73181692", "Iron or steel nuts (fasteners)", "iron_steel", 0, 0, 0),
    ("72081000", "Hot-rolled flat-rolled iron/non-alloy steel coils", "iron_steel", 0, 0, 0),
    ("72104900", "Zinc-coated flat-rolled iron/steel products", "iron_steel", 0, 0, 0),
    ("73089059", "Iron or steel structures and panels", "iron_steel", 0, 0, 0),
    ("76011000", "Unwrought aluminium, not alloyed", "aluminium", 0, 0, 0),
    ("76012020", "Unwrought aluminium alloys, slabs and billets", "aluminium", 0, 0, 0),
    ("76042910", "Aluminium alloy bars and rods", "aluminium", 0, 0, 0),
    ("76061220", "Aluminium alloy rectangular plates and sheets", "aluminium", 0, 0, 0),
    ("25232900", "Portland cement (other than white)", "cement", 1, 0, 0),
    ("25231000", "Cement clinker", "cement", 1, 0, 0),
    ("31021010", "Urea fertiliser (>45% nitrogen)", "fertilisers", 1, 1, 0),
    ("31023090", "Ammonium nitrate fertiliser", "fertilisers", 1, 1, 0),
    ("28141000", "Anhydrous ammonia", "fertilisers", 1, 1, 0),
    ("27160000", "Electrical energy", "electricity", 1, 0, 1),
    ("28041000", "Hydrogen", "hydrogen", 0, 0, 1),
]

ANNEX_III_EXEMPT_DATA: list[tuple[str, str, Optional[str], str]] = [
    ("CH", "Switzerland", None, "Linked EU-Swiss ETS (Annex III Section 1)"),
    ("LI", "Liechtenstein", None, "EEA/Swiss customs union (Annex III Section 1)"),
    ("NO", "Norway", "2026-12-31", "Exempt through 2026-12-31; subject to CBAM shift effective 2027-01-01"),
    ("IS", "Iceland", "2026-12-31", "Exempt through 2026-12-31; subject to CBAM shift effective 2027-01-01"),
    ("DE-BUS", "Büsingen", None, "Annex III Section 2 territory"),
    ("DE-HEL", "Heligoland", None, "Annex III Section 2 territory"),
    ("IT-LIV", "Livigno", None, "Annex III Section 2 territory"),
    ("ES-CEU", "Ceuta", None, "Annex III Section 2 territory"),
    ("ES-MEL", "Melilla", None, "Annex III Section 2 territory"),
]

# Raw text fields allow exact representation of IR 2026/1740 blank / "-" entries
# that MUST trigger the "Other countries and territories" fallback.
IR_2026_1740_DEFAULTS_DATA: list[tuple[str, str, str, str, str]] = [
    # Iron & Steel Fasteners (CN 73181595)
    ("73181595", "VN", "Viet Nam", "3.42", "0.62"),
    ("73181595", "CN", "China", "3.15", "0.58"),
    ("73181595", "IN", "India", "3.85", "0.74"),
    ("73181595", "TW", "Taiwan", "2.64", "0.49"),
    ("73181595", "TR", "Türkiye", "2.18", "0.42"),
    ("73181595", "MY", "Malaysia", "-", "-"),  # Explicit dash -> triggers OTHER fallback
    ("73181595", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "3.28", "0.61"),
    # Nuts (CN 73181692)
    ("73181692", "VN", "Viet Nam", "3.36", "0.60"),
    ("73181692", "CN", "China", "3.10", "0.56"),
    ("73181692", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "3.22", "0.59"),
    # Hot-rolled steel coils (CN 72081000)
    ("72081000", "TR", "Türkiye", "1.95", "0.31"),
    ("72081000", "IN", "India", "3.12", "0.48"),
    ("72081000", "CN", "China", "2.48", "0.39"),
    ("72081000", "KR", "South Korea", "2.04", "0.33"),
    ("72081000", "GB", "United Kingdom", "1.82", "0.24"),
    ("72081000", "BR", "Brazil", "", ""),  # Explicit blank -> triggers OTHER fallback
    ("72081000", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "2.56", "0.40"),
    # Galvanised steel (CN 72104900)
    ("72104900", "IN", "India", "3.34", "0.52"),
    ("72104900", "VN", "Viet Nam", "2.98", "0.46"),
    ("72104900", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "2.84", "0.45"),
    # Steel structures (CN 73089059)
    ("73089059", "TR", "Türkiye", "2.12", "0.38"),
    ("73089059", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "2.65", "0.44"),
    # Unwrought aluminium (CN 76011000)
    ("76011000", "AE", "United Arab Emirates", "1.92", "4.10"),
    ("76011000", "BH", "Bahrain", "2.05", "4.45"),
    ("76011000", "NO", "Norway", "1.52", "0.28"),
    ("76011000", "IS", "Iceland", "1.55", "0.25"),
    ("76011000", "IN", "India", "2.48", "12.80"),
    ("76011000", "CN", "China", "2.24", "10.60"),
    ("76011000", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "2.35", "8.40"),
    # Unwrought aluminium alloys (CN 76012020)
    ("76012020", "AE", "United Arab Emirates", "1.96", "4.15"),
    ("76012020", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "2.40", "8.50"),
    # Aluminium bars/profiles (CN 76042910)
    ("76042910", "TR", "Türkiye", "2.45", "5.10"),
    ("76042910", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "2.75", "8.90"),
    # Aluminium sheets (CN 76061220)
    ("76061220", "CN", "China", "2.62", "10.90"),
    ("76061220", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "2.72", "8.80"),
    # Cement (CN 25232900 & 25231000)
    ("25232900", "TR", "Türkiye", "0.74", "0.09"),
    ("25232900", "MA", "Morocco", "0.78", "0.11"),
    ("25232900", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "0.82", "0.12"),
    ("25231000", "TR", "Türkiye", "0.86", "0.07"),
    ("25231000", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "0.91", "0.08"),
    # Fertilisers (CN 31021010, 31023090, 28141000)
    ("31021010", "EG", "Egypt", "1.62", "0.18"),
    ("31021010", "DZ", "Algeria", "1.68", "0.19"),
    ("31021010", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "1.88", "0.24"),
    ("31023090", "EG", "Egypt", "2.15", "0.21"),
    ("31023090", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "2.40", "0.26"),
    ("28141000", "TT", "Trinidad and Tobago", "2.10", "0.14"),
    ("28141000", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "2.38", "0.20"),
    # Electricity & Hydrogen (zero 50t exemption)
    ("27160000", "RS", "Serbia", "0.72", "0.00"),
    ("27160000", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "0.55", "0.00"),
    ("28041000", "MA", "Morocco", "9.40", "0.00"),
    ("28041000", OTHER_COUNTRIES_CODE, OTHER_COUNTRIES_LABEL, "10.40", "0.00"),
]

# IR (EU) 2025/2620 Free Allocation Benchmarks: Column A (BM*) for default route, Column B (BM) for actual route
IR_2025_2620_BENCHMARKS_DATA: list[tuple[str, float, float]] = [
    ("73181595", 1.370, 1.480),
    ("73181692", 1.370, 1.480),
    ("72081000", 1.370, 1.450),
    ("72104900", 1.420, 1.510),
    ("73089059", 1.370, 1.460),
    ("76011000", 1.464, 1.514),
    ("76012020", 1.464, 1.514),
    ("76042910", 1.520, 1.580),
    ("76061220", 1.520, 1.580),
    ("25232900", 0.693, 0.722),
    ("25231000", 0.766, 0.798),
    ("31021010", 1.570, 1.622),
    ("31023090", 1.680, 1.740),
    ("28141000", 1.570, 1.619),
    ("27160000", 0.000, 0.000),
    ("28041000", 6.840, 6.840),
]

# IR (EU) 2025/2548 2026 quarterly EU ETS certificate prices + 2027 reference strip
IR_2025_2548_ETS_PRICES_DATA: list[tuple[int, str, float, str]] = [
    (2026, "Q1", 75.36, "IR (EU) 2025/2548 Official Q1 2026 Average"),
    (2026, "Q2", 75.28, "IR (EU) 2025/2548 Official Q2 2026 Average"),
    (2026, "Q3", 82.32, "IR (EU) 2025/2548 Official Q3 2026 Average"),
    (2026, "Q4", 82.32, "IR (EU) 2025/2548 Q4 2026 Carry-Forward Reference"),
    (2027, "Q1", 85.40, "2027 Weekly Auction Reference (Q1)"),
    (2027, "Q2", 86.10, "2027 Weekly Auction Reference (Q2)"),
    (2027, "Q3", 87.50, "2027 Weekly Auction Reference (Q3)"),
    (2027, "Q4", 89.00, "2027 Weekly Auction Reference (Q4)"),
]

# IR (EU) 2026/2498 Article 9 carbon prices effectively paid in third countries
IR_2026_2498_CARBON_PRICES_DATA: list[tuple[str, str, str, float, str]] = [
    ("GB", "UK_ETS", "United Kingdom Emissions Trading Scheme", 48.50, "iron_steel,aluminium,cement,fertilisers,hydrogen,electricity"),
    ("KR", "KR_ETS", "Korea Emissions Trading Scheme", 8.20, "iron_steel,aluminium,cement,fertilisers"),
    ("CN", "CN_ETS", "China National Carbon Market (Steel/Cement/Alu Expansion)", 11.40, "iron_steel,aluminium,cement,electricity"),
    ("TR", "TR_ETS", "Türkiye Pilot Emissions Trading System", 6.50, "iron_steel,aluminium,cement"),
    ("CA", "CA_OBPS", "Canada Output-Based Pricing System", 54.00, "iron_steel,aluminium,cement,fertilisers"),
    ("ZA", "ZA_CTAX", "South Africa Carbon Tax Act", 9.80, "iron_steel,aluminium,cement"),
]


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_rulepack(output_dir: Path) -> tuple[Path, str]:
    """Deterministically builds `eu-cbam-rules-v2026.12.sqlite` and writes its `.sha256` sidecar."""
    output_dir.mkdir(parents=True, exist_ok=True)
    db_path = output_dir / RULEPACK_FILENAME
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA page_size = 4096;")
        conn.execute("PRAGMA journal_mode = DELETE;")
        conn.execute("PRAGMA foreign_keys = ON;")

        conn.executescript(
            """
            CREATE TABLE manifest (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE annex_i_cn_scope (
                cn_code_8 TEXT PRIMARY KEY,
                description TEXT NOT NULL,
                sector TEXT NOT NULL,
                indirect_emissions_included INTEGER NOT NULL,
                is_fertiliser INTEGER NOT NULL,
                exempt_from_50t_threshold INTEGER NOT NULL
            );

            CREATE TABLE annex_iii_exempt_origins (
                country_code TEXT PRIMARY KEY,
                country_name TEXT NOT NULL,
                effective_until TEXT,
                legal_basis TEXT NOT NULL
            );

            CREATE TABLE ir_2026_1740_defaults (
                cn_code_8 TEXT NOT NULL,
                country_code TEXT NOT NULL,
                country_name TEXT NOT NULL,
                direct_see_raw TEXT NOT NULL,
                indirect_see_raw TEXT NOT NULL,
                PRIMARY KEY (cn_code_8, country_code)
            );

            CREATE TABLE ir_2025_2620_benchmarks (
                cn_code_8 TEXT PRIMARY KEY,
                column_a_bm_star REAL NOT NULL,
                column_b_bm REAL NOT NULL
            );

            CREATE TABLE ir_2025_2548_ets_prices (
                reporting_year INTEGER NOT NULL,
                quarter TEXT NOT NULL,
                ets_price_eur REAL NOT NULL,
                source_note TEXT NOT NULL,
                PRIMARY KEY (reporting_year, quarter)
            );

            CREATE TABLE ir_2026_2498_carbon_prices (
                country_code TEXT PRIMARY KEY,
                scheme_code TEXT NOT NULL,
                scheme_name TEXT NOT NULL,
                effective_eur_per_tco2 REAL NOT NULL,
                eligible_sectors TEXT NOT NULL
            );
            """
        )

        conn.executemany(
            "INSERT INTO manifest (key, value) VALUES (?, ?)",
            [
                ("ruleset_version", __ruleset_version__),
                ("rulepack_filename", RULEPACK_FILENAME),
                (
                    "regulations",
                    "Reg. (EU) 2023/956; Reg. (EU) 2025/2083; IR 2025/2548; IR 2025/2619; IR 2025/2620; IR 2026/1740; IR 2026/2498",
                ),
            ],
        )
        conn.executemany(
            "INSERT INTO annex_i_cn_scope VALUES (?, ?, ?, ?, ?, ?)",
            ANNEX_I_CN_DATA,
        )
        conn.executemany(
            "INSERT INTO annex_iii_exempt_origins VALUES (?, ?, ?, ?)",
            ANNEX_III_EXEMPT_DATA,
        )
        conn.executemany(
            "INSERT INTO ir_2026_1740_defaults VALUES (?, ?, ?, ?, ?)",
            IR_2026_1740_DEFAULTS_DATA,
        )
        conn.executemany(
            "INSERT INTO ir_2025_2620_benchmarks VALUES (?, ?, ?)",
            IR_2025_2620_BENCHMARKS_DATA,
        )
        conn.executemany(
            "INSERT INTO ir_2025_2548_ets_prices VALUES (?, ?, ?, ?)",
            IR_2025_2548_ETS_PRICES_DATA,
        )
        conn.executemany(
            "INSERT INTO ir_2026_2498_carbon_prices VALUES (?, ?, ?, ?, ?)",
            IR_2026_2498_CARBON_PRICES_DATA,
        )
        conn.commit()
    finally:
        conn.close()

    digest = compute_file_sha256(db_path)
    sidecar = db_path.with_suffix(db_path.suffix + ".sha256")
    sidecar.write_text(f"{digest}  {RULEPACK_FILENAME}\n", encoding="utf-8")
    return db_path, digest


def verify_rulepack_sha256(db_path: Path, expected_sha256: Optional[str] = None) -> str:
    """Verifies rulepack SHA-256 against an explicit digest or its `.sha256` sidecar."""
    if not db_path.exists():
        raise RulepackIntegrityError(f"Rulepack not found: {db_path}")

    actual = compute_file_sha256(db_path)
    if expected_sha256 is None:
        sidecar = db_path.with_suffix(db_path.suffix + ".sha256")
        if not sidecar.exists():
            raise RulepackIntegrityError(f"Missing SHA-256 sidecar: {sidecar}")
        expected_sha256 = sidecar.read_text(encoding="utf-8").strip().split()[0]

    if actual != expected_sha256.lower():
        raise RulepackIntegrityError(
            f"Rulepack SHA-256 mismatch for {db_path.name}: expected {expected_sha256}, got {actual}"
        )
    return actual


class RulepackRepository:
    """Read-only verified query layer over `eu-cbam-rules-v2026.12.sqlite`."""

    def __init__(self, db_path: Path, verify: bool = True) -> None:
        self.db_path = db_path
        self.sha256 = verify_rulepack_sha256(db_path) if verify else compute_file_sha256(db_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def get_manifest(self) -> RulesetManifest:
        return RulesetManifest(
            ruleset_version=__ruleset_version__,
            rulepack_filename=self.db_path.name,
            sqlite_sha256=self.sha256,
        )

    def lookup_cn_scope(self, cn_code_8: str) -> Optional[CNScopeEntry]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM annex_i_cn_scope WHERE cn_code_8 = ?", (cn_code_8.strip(),)
            ).fetchone()
        if row is None:
            return None
        return CNScopeEntry(
            cn_code_8=row["cn_code_8"],
            description=row["description"],
            sector=row["sector"],
            indirect_emissions_included=bool(row["indirect_emissions_included"]),
            is_fertiliser=bool(row["is_fertiliser"]),
            exempt_from_50t_threshold=bool(row["exempt_from_50t_threshold"]),
        )

    def is_annex_iii_exempt(self, country_code: str, declaration_date: date) -> bool:
        """Checks Annex III exemption, enforcing the Jan 1, 2027 Norway/Iceland shift."""
        code = country_code.strip().upper()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT effective_until FROM annex_iii_exempt_origins WHERE country_code = ?",
                (code,),
            ).fetchone()
        if row is None:
            return False
        effective_until = row["effective_until"]
        if effective_until is None:
            return True
        return declaration_date <= date.fromisoformat(effective_until)

    def lookup_default_emissions(self, cn_code_8: str, country_code: str) -> DefaultEmissionLookup:
        """Resolves IR 2026/1740 defaults with 'Other countries and territories' fallback for blank/'-'."""
        cn = cn_code_8.strip()
        country = country_code.strip().upper()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT country_code, direct_see_raw, indirect_see_raw "
                "FROM ir_2026_1740_defaults WHERE cn_code_8 = ? AND country_code = ?",
                (cn, country),
            ).fetchone()

            use_fallback = False
            if row is None:
                use_fallback = True
            else:
                direct_raw = row["direct_see_raw"].strip()
                indirect_raw = row["indirect_see_raw"].strip()
                if direct_raw in ("", "-") or indirect_raw in ("", "-"):
                    use_fallback = True

            if use_fallback:
                fb = conn.execute(
                    "SELECT country_code, direct_see_raw, indirect_see_raw "
                    "FROM ir_2026_1740_defaults WHERE cn_code_8 = ? AND country_code = ?",
                    (cn, OTHER_COUNTRIES_CODE),
                ).fetchone()
                if fb is None:
                    raise KeyError(f"No IR 2026/1740 default or fallback found for CN {cn}")
                return DefaultEmissionLookup(
                    cn_code_8=cn,
                    requested_country=country,
                    resolved_country=OTHER_COUNTRIES_LABEL,
                    direct_see=float(fb["direct_see_raw"]),
                    indirect_see=float(fb["indirect_see_raw"]),
                    used_other_countries_fallback=True,
                )

            return DefaultEmissionLookup(
                cn_code_8=cn,
                requested_country=country,
                resolved_country=row["country_code"],
                direct_see=float(row["direct_see_raw"]),
                indirect_see=float(row["indirect_see_raw"]),
                used_other_countries_fallback=False,
            )

    def lookup_benchmark(self, cn_code_8: str) -> BenchmarkEntry:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT cn_code_8, column_a_bm_star, column_b_bm "
                "FROM ir_2025_2620_benchmarks WHERE cn_code_8 = ?",
                (cn_code_8.strip(),),
            ).fetchone()
        if row is None:
            raise KeyError(f"No IR 2025/2620 benchmark found for CN {cn_code_8}")
        return BenchmarkEntry(
            cn_code_8=row["cn_code_8"],
            column_a_bm_star=float(row["column_a_bm_star"]),
            column_b_bm=float(row["column_b_bm"]),
        )

    def lookup_ets_price(self, reporting_year: int, quarter: str) -> float:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT ets_price_eur FROM ir_2025_2548_ets_prices "
                "WHERE reporting_year = ? AND quarter = ?",
                (reporting_year, quarter.upper()),
            ).fetchone()
            if row is not None:
                return float(row["ets_price_eur"])
            latest = conn.execute(
                "SELECT ets_price_eur FROM ir_2025_2548_ets_prices "
                "ORDER BY reporting_year DESC, quarter DESC LIMIT 1"
            ).fetchone()
            if latest is None:
                raise KeyError("No ETS prices available in rulepack")
            return float(latest["ets_price_eur"])

    def lookup_foreign_carbon_price(
        self, country_code: str, sector: str
    ) -> Optional[ForeignCarbonScheme]:
        code = country_code.strip().upper()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM ir_2026_2498_carbon_prices WHERE country_code = ?",
                (code,),
            ).fetchone()
        if row is None:
            return None
        sectors = tuple(s.strip() for s in row["eligible_sectors"].split(",") if s.strip())
        if sector not in sectors:
            return None
        return ForeignCarbonScheme(
            country_code=row["country_code"],
            scheme_code=row["scheme_code"],
            scheme_name=row["scheme_name"],
            effective_eur_per_tco2=float(row["effective_eur_per_tco2"]),
            eligible_sectors=sectors,
        )
