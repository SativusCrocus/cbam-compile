"""Deterministic EU Customs Parsers for IR (EU) 2025/2619 Art. 2 fields.

Supports:
- UCC H1 XML declarations
- German ATLAS XML import releases
- Spanish DUA (XML or structured key=value/pipe format)
- Standardized customs broker CSVs

Extracts all 8 mandatory IR 2025/2619 Art. 2 fields:
1. eori
2. cbam_account_or_y_code (Y128 / Y137 / Y238 or CBAM account number)
3. cn_code_8
4. net_mass_tonnes
5. country_of_origin
6. declaration_date
7. customs_procedure
8. mrn
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal, Optional

from lxml import etree

from cbam_compile.models import CustomsProcedure
from cbam_compile.rulepack import compute_file_sha256

CLIFF_ELIGIBLE_PROCEDURES: frozenset[CustomsProcedure] = frozenset(
    {
        CustomsProcedure.RELEASE_FOR_FREE_CIRCULATION,
        CustomsProcedure.INWARD_PROCESSING_DISCHARGE,
    }
)


@dataclass(frozen=True)
class RawCustomsDeclarationLine:
    eori: str
    cbam_account_or_y_code: str
    cn_code_8: str
    net_mass_tonnes: float
    country_of_origin: str
    declaration_date: date
    customs_procedure: CustomsProcedure
    mrn: str
    item_number: int
    supplier_name: str
    source_format: Literal["UCC_H1_XML", "ATLAS_XML", "SPANISH_DUA", "BROKER_CSV"]
    source_file_sha256: str


def normalize_customs_procedure(raw_value: str) -> CustomsProcedure:
    """Maps numeric EU customs procedure codes (e.g. 40, 4000, 4051, 51, 71, T1) or names."""
    v = raw_value.strip().upper().replace("-", "_").replace(" ", "_")
    mapping: dict[str, CustomsProcedure] = {
        "40": CustomsProcedure.RELEASE_FOR_FREE_CIRCULATION,
        "4000": CustomsProcedure.RELEASE_FOR_FREE_CIRCULATION,
        "42": CustomsProcedure.RELEASE_FOR_FREE_CIRCULATION,
        "4200": CustomsProcedure.RELEASE_FOR_FREE_CIRCULATION,
        "RELEASE_FOR_FREE_CIRCULATION": CustomsProcedure.RELEASE_FOR_FREE_CIRCULATION,
        "FREE_CIRCULATION": CustomsProcedure.RELEASE_FOR_FREE_CIRCULATION,
        "4051": CustomsProcedure.INWARD_PROCESSING_DISCHARGE,
        "INWARD_PROCESSING_DISCHARGE": CustomsProcedure.INWARD_PROCESSING_DISCHARGE,
        "IP_DISCHARGE": CustomsProcedure.INWARD_PROCESSING_DISCHARGE,
        "51": CustomsProcedure.INWARD_PROCESSING_ENTRY,
        "5100": CustomsProcedure.INWARD_PROCESSING_ENTRY,
        "INWARD_PROCESSING_ENTRY": CustomsProcedure.INWARD_PROCESSING_ENTRY,
        "INWARD_PROCESSING": CustomsProcedure.INWARD_PROCESSING_ENTRY,
        "71": CustomsProcedure.CUSTOMS_WAREHOUSING,
        "7100": CustomsProcedure.CUSTOMS_WAREHOUSING,
        "CUSTOMS_WAREHOUSING": CustomsProcedure.CUSTOMS_WAREHOUSING,
        "WAREHOUSING": CustomsProcedure.CUSTOMS_WAREHOUSING,
        "T1": CustomsProcedure.TRANSIT,
        "TRANSIT": CustomsProcedure.TRANSIT,
        "53": CustomsProcedure.TEMPORARY_ADMISSION,
        "5300": CustomsProcedure.TEMPORARY_ADMISSION,
        "TEMPORARY_ADMISSION": CustomsProcedure.TEMPORARY_ADMISSION,
        "31": CustomsProcedure.RE_EXPORT,
        "3151": CustomsProcedure.RE_EXPORT,
        "RE_EXPORT": CustomsProcedure.RE_EXPORT,
    }
    if v in mapping:
        return mapping[v]
    raise ValueError(f"Unsupported customs procedure code: {raw_value!r}")


def classify_declarant_status(
    cbam_account_or_y_code: str,
) -> Literal["AUTHORIZED_Y128", "DE_MINIMIS_Y137", "PENDING_Y238", "ACCOUNT_REGISTERED", "UNVERIFIED"]:
    code = cbam_account_or_y_code.strip().upper()
    if code == "Y128":
        return "AUTHORIZED_Y128"
    if code == "Y137":
        return "DE_MINIMIS_Y137"
    if code == "Y238":
        return "PENDING_Y238"
    if code.startswith("CBAM-"):
        return "ACCOUNT_REGISTERED"
    return "UNVERIFIED"


def quarter_from_date(d: date) -> Literal["Q1", "Q2", "Q3", "Q4"]:
    if d.month <= 3:
        return "Q1"
    if d.month <= 6:
        return "Q2"
    if d.month <= 9:
        return "Q3"
    return "Q4"


def _clean_cn_code(raw_cn: str) -> str:
    digits = re.sub(r"\D", "", raw_cn)
    if len(digits) < 8:
        raise ValueError(f"CN code must have at least 8 digits, got {raw_cn!r}")
    return digits[:8]


def _local_text(node: etree._Element, local_names: tuple[str, ...]) -> Optional[str]:
    for name in local_names:
        found = node.xpath(f".//*[local-name()='{name}']/text()")
        if found and found[0].strip():
            return found[0].strip()
    return None


def parse_xml_declaration(path: Path) -> list[RawCustomsDeclarationLine]:
    """Parses German ATLAS XML, UCC H1 XML, or Spanish DUA XML declarations."""
    file_sha = compute_file_sha256(path)
    parser = etree.XMLParser(
        resolve_entities=False, load_dtd=False, no_network=True, huge_tree=False
    )
    tree = etree.parse(str(path), parser)
    if tree.docinfo.doctype:
        raise ValueError("Customs declarations must not contain a document type declaration")
    root = tree.getroot()
    root_local = etree.QName(root).localname.upper()

    source_format: Literal["UCC_H1_XML", "ATLAS_XML", "SPANISH_DUA"]
    if "ATLAS" in root_local or "CUSTST" in root_local or "E_DEC_IMP" in root_local:
        source_format = "ATLAS_XML"
    elif "DUA" in root_local or "AEAT" in root_local:
        source_format = "SPANISH_DUA"
    else:
        source_format = "UCC_H1_XML"

    header_mrn = _local_text(root, ("MRN", "LRN", "DocumentReferenceNumber", "NumeroDUA")) or "UNKNOWN-MRN"
    header_eori = _local_text(root, ("EORI", "ImporterEORI", "DeclarantEORI", "TIN", "NIFDeclarante")) or ""
    header_date_str = _local_text(
        root,
        ("DeclarationDate", "AcceptanceDate", "ReleaseDate", "DatumAnnahme", "FechaAdmision"),
    )
    if not header_date_str:
        raise ValueError(f"Missing declaration date in XML file {path.name}")
    header_date = date.fromisoformat(header_date_str[:10])
    header_cbam = (
        _local_text(root, ("CBAMAccountNumber", "CBAMCode", "YCode", "AdditionalDocumentCode"))
        or "Y137"
    )

    items = root.xpath(
        ".//*[local-name()='GoodsShipmentItem' or local-name()='GoodsItem' "
        "or local-name()='Position' or local-name()='Partida']"
    )
    if not items:
        raise ValueError(f"No goods item elements found in XML declaration {path.name}")

    lines: list[RawCustomsDeclarationLine] = []
    for idx, item in enumerate(items, start=1):
        item_num_str = _local_text(item, ("ItemNumber", "SequenceNumber", "Positionsnummer", "NumeroPartida"))
        item_number = int(item_num_str) if item_num_str and item_num_str.isdigit() else idx

        eori = _local_text(item, ("EORI", "ImporterEORI", "TIN")) or header_eori
        if not eori:
            raise ValueError(f"Missing EORI in {path.name} item {item_number}")

        cbam_code = (
            _local_text(
                item,
                ("CBAMAccountOrYCode", "CBAMAccountNumber", "YCode", "DocumentType", "CodigoCBAM"),
            )
            or header_cbam
        )
        cn_raw = _local_text(
            item,
            ("CNCode", "CombinedNomenclatureCode", "CommodityCode", "Warennummer", "CodigoMercancia"),
        )
        if not cn_raw:
            raise ValueError(f"Missing CN code in {path.name} item {item_number}")

        mass_tonnes_raw = _local_text(item, ("NetMassTonnes", "EigenmasseTonnen"))
        if mass_tonnes_raw is not None:
            net_mass_tonnes = float(mass_tonnes_raw)
        else:
            mass_kg_raw = _local_text(item, ("NetMassKg", "NetMass", "Eigenmasse", "MasaNeta"))
            if mass_kg_raw is None:
                raise ValueError(f"Missing net mass in {path.name} item {item_number}")
            net_mass_tonnes = float(mass_kg_raw) / 1000.0

        origin = _local_text(
            item,
            ("CountryOfOrigin", "OriginCountry", "Ursprungsland", "PaisOrigen"),
        )
        if not origin:
            raise ValueError(f"Missing country of origin in {path.name} item {item_number}")

        proc_raw = _local_text(
            item,
            ("CustomsProcedure", "ProcedureCode", "Verfahren", "RegimenAduanero"),
        )
        if not proc_raw:
            raise ValueError(f"Missing customs procedure in {path.name} item {item_number}")

        item_date_raw = _local_text(item, ("DeclarationDate", "AcceptanceDate", "ReleaseDate"))
        decl_date = date.fromisoformat(item_date_raw[:10]) if item_date_raw else header_date
        mrn = _local_text(item, ("MRN",)) or header_mrn
        supplier = (
            _local_text(item, ("SupplierName", "ExporterName", "ConsignorName", "Lieferant", "Exportador"))
            or "UNKNOWN_SUPPLIER"
        )

        lines.append(
            RawCustomsDeclarationLine(
                eori=eori.strip().upper(),
                cbam_account_or_y_code=cbam_code.strip().upper(),
                cn_code_8=_clean_cn_code(cn_raw),
                net_mass_tonnes=round(net_mass_tonnes, 6),
                country_of_origin=origin.strip().upper(),
                declaration_date=decl_date,
                customs_procedure=normalize_customs_procedure(proc_raw),
                mrn=mrn.strip().upper(),
                item_number=item_number,
                supplier_name=supplier.strip(),
                source_format=source_format,
                source_file_sha256=file_sha,
            )
        )
    return lines


def parse_spanish_dua_text(path: Path) -> list[RawCustomsDeclarationLine]:
    """Parses flat Spanish DUA key=value or pipe-delimited export files."""
    file_sha = compute_file_sha256(path)
    lines: list[RawCustomsDeclarationLine] = []
    raw_lines = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    for idx, line in enumerate(raw_lines, start=1):
        kv: dict[str, str] = {}
        for part in line.split("|"):
            if "=" in part:
                k, v = part.split("=", 1)
                kv[k.strip().upper()] = v.strip()
        if not kv:
            continue
        mass_t = float(kv["NET_MASS_TONNES"]) if "NET_MASS_TONNES" in kv else float(kv["MASA_NETA_KG"]) / 1000.0
        lines.append(
            RawCustomsDeclarationLine(
                eori=kv["EORI"].upper(),
                cbam_account_or_y_code=kv.get("CBAM_CODE", kv.get("Y_CODE", "Y137")).upper(),
                cn_code_8=_clean_cn_code(kv.get("CN_CODE", kv["PARTIDA_CN"])),
                net_mass_tonnes=round(mass_t, 6),
                country_of_origin=kv.get("ORIGIN", kv["PAIS_ORIGEN"]).upper(),
                declaration_date=date.fromisoformat(kv.get("DATE", kv["FECHA_ADMISION"])[:10]),
                customs_procedure=normalize_customs_procedure(kv.get("PROCEDURE", kv["REGIMEN"])),
                mrn=kv.get("MRN", kv["NUMERO_DUA"]).upper(),
                item_number=int(kv.get("ITEM", idx)),
                supplier_name=kv.get("SUPPLIER", kv.get("EXPORTADOR", "UNKNOWN_SUPPLIER")),
                source_format="SPANISH_DUA",
                source_file_sha256=file_sha,
            )
        )
    return lines


def parse_broker_csv(path: Path) -> list[RawCustomsDeclarationLine]:
    """Parses standardized customs broker CSV files."""
    file_sha = compute_file_sha256(path)
    lines: list[RawCustomsDeclarationLine] = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for idx, row in enumerate(reader, start=1):
            norm = {k.strip().lower(): (v.strip() if v is not None else "") for k, v in row.items() if k}
            if not any(norm.values()):
                continue
            if norm.get("net_mass_tonnes"):
                mass_t = float(norm["net_mass_tonnes"])
            elif norm.get("net_mass_kg"):
                mass_t = float(norm["net_mass_kg"]) / 1000.0
            else:
                raise ValueError(f"Row {idx} missing net_mass_tonnes / net_mass_kg in {path.name}")

            lines.append(
                RawCustomsDeclarationLine(
                    eori=norm["eori"].upper(),
                    cbam_account_or_y_code=norm["cbam_account_or_y_code"].upper(),
                    cn_code_8=_clean_cn_code(norm["cn_code_8"]),
                    net_mass_tonnes=round(mass_t, 6),
                    country_of_origin=norm["country_of_origin"].upper(),
                    declaration_date=date.fromisoformat(norm["declaration_date"][:10]),
                    customs_procedure=normalize_customs_procedure(norm["customs_procedure"]),
                    mrn=norm["mrn"].upper(),
                    item_number=int(norm["item_number"]) if norm.get("item_number") else idx,
                    supplier_name=norm.get("supplier_name") or "UNKNOWN_SUPPLIER",
                    source_format="BROKER_CSV",
                    source_file_sha256=file_sha,
                )
            )
    return lines


def parse_customs_file(path: Path) -> list[RawCustomsDeclarationLine]:
    """Auto-detects format and parses UCC H1 XML, ATLAS XML, Spanish DUA, or broker CSV."""
    suffix = path.suffix.lower()
    if suffix == ".xml":
        return parse_xml_declaration(path)
    if suffix == ".csv":
        return parse_broker_csv(path)
    if suffix in (".dua", ".txt"):
        return parse_spanish_dua_text(path)
    raise ValueError(f"Unsupported customs file extension: {path.suffix!r}")
