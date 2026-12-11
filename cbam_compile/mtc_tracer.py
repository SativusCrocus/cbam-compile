"""Gated EN 10204 3.1 / EN 10168 Mill Test Certificate (MTC) Tracer.

Triggered ONLY on above-breakeven trader-sourced SKUs (`PURSUE_O3CI_ACTUAL`),
preventing unnecessary OCR/LLM extraction spend on `LOCK_TO_DEFAULT` SKUs.

Extracts:
- Producing works name (EN 10168 A01)
- Works address / mill location (EN 10168 A02)
- Heat / cast number (EN 10168 B07)
- Steel / alloy grade (EN 10168 B02)
- Chemical composition elements (EN 10168 C71-C92)

Supports local plain-text / pypdf / optional Docling extraction plus an
optional Gemini 2.5 / 3.1 Flash-Lite fallback interface when local extraction
is incomplete and `GEMINI_API_KEY` is configured.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Optional

from cbam_compile.models import ArbitrageDecision, InstallationProvenance
from cbam_compile.rulepack import compute_file_sha256


class MTCGateBlockedError(PermissionError):
    """Raised when trace-mtc is invoked on a sub-breakeven LOCK_TO_DEFAULT SKU without --force."""


def _read_document_text(path: Path) -> tuple[str, str]:
    """Reads text from .txt, .pdf (via Docling if installed, else pypdf), returning (text, engine)."""
    suffix = path.suffix.lower()
    if suffix in (".txt", ".md", ".mtc"):
        return path.read_text(encoding="utf-8", errors="replace"), "LOCAL_REGEX"

    if suffix == ".pdf":
        # Prefer Docling if optional extra is installed
        try:
            from docling.document_converter import DocumentConverter  # type: ignore[import-not-found]

            converter = DocumentConverter()
            result = converter.convert(str(path))
            return result.document.export_to_markdown(), "DOCLING"
        except ImportError:
            pass

        # Deterministic pypdf fallback
        try:
            from pypdf import PdfReader  # type: ignore[import-not-found]

            reader = PdfReader(str(path))
            pages = [page.extract_text() or "" for page in reader.pages]
            return "\n".join(pages), "LOCAL_REGEX"
        except ImportError as exc:
            raise RuntimeError(
                "PDF extraction requires `pypdf` or optional `docling` extra (`pip install cbam-compile[ocr]`)."
            ) from exc

    return path.read_text(encoding="utf-8", errors="replace"), "LOCAL_REGEX"


def _regex_extract_mtc_fields(text: str) -> dict[str, object]:
    """Deterministic EN 10168 field extractor for A01, A02, B02, B07, and C71-C92."""
    def first_match(patterns: list[str]) -> Optional[str]:
        for pat in patterns:
            m = re.search(pat, text, flags=re.IGNORECASE | re.MULTILINE)
            if m:
                val = m.group(1).strip().strip(":|-").strip()
                if val:
                    return val
        return None

    works_name = first_match(
        [
            r"(?:^|\b)A01\b[^\n:]*[:\-]\s*(.+)$",
            r"(?:Manufacturer|Producing\s+Works|Mill\s+Name)\s*[:\-]\s*(.+)$",
        ]
    )
    works_address = first_match(
        [
            r"(?:^|\b)A02\b[^\n:]*[:\-]\s*(.+)$",
            r"(?:Works\s+Address|Plant\s+Address|Mill\s+Location)\s*[:\-]\s*(.+)$",
        ]
    )
    trader_name = first_match(
        [
            r"(?:Trader|Seller|Distributor|Exporter)\s*[:\-]\s*(.+)$",
        ]
    )
    alloy_grade_b02 = first_match(
        [
            r"(?:^|\b)B02\b[^\n:]*[:\-]\s*(.+)$",
            r"(?:Steel\s+Grade|Alloy\s+Grade|Material\s+Grade|Grade)\s*[:\-]\s*(.+)$",
        ]
    )
    heat_cast_b07 = first_match(
        [
            r"(?:^|\b)B07\b[^\n:]*[:\-]\s*([A-Z0-9\-\/]+)",
            r"(?:Heat\s*(?:No\.?|Number)|Cast\s*(?:No\.?|Number)|Schmelznummer)\s*[:\-]\s*([A-Z0-9\-\/]+)",
        ]
    )

    # EN 10168 C71-C92 chemical composition table extraction
    chem: dict[str, str] = {}
    for code_num, symbol, val in re.findall(
        r"\b(C(?:7[1-9]|8[0-9]|9[0-2]))\s*(?:\(([A-Za-z]{1,2})\))?\s*[:=\-]\s*([0-9]+(?:\.[0-9]+)?\s*%?)",
        text,
        flags=re.IGNORECASE,
    ):
        key = f"{code_num.upper()}({symbol})" if symbol else code_num.upper()
        chem[key] = val.strip()

    # Also capture inline element pairs like "C=0.22% Mn=0.85% Cr=0.14%"
    if not chem:
        for elem, val in re.findall(
            r"\b(C|Si|Mn|P|S|Cr|Mo|Ni|Cu|Al|Ti|V|Nb|B)\s*[:=]\s*([0-9]+\.[0-9]+\s*%?)",
            text,
        ):
            chem[elem] = val.strip()

    return {
        "trader_name": trader_name,
        "works_name": works_name,
        "works_address": works_address,
        "heat_cast_number_b07": heat_cast_b07,
        "alloy_grade_b02": alloy_grade_b02,
        "chemical_composition_c71_c92": chem,
    }


def _gemini_flash_lite_fallback(
    text: str,
    model_name: str = "gemini-2.5-flash-lite",
) -> Optional[dict[str, object]]:
    """Optional Gemini 2.5 / 3.1 Flash-Lite structured extraction fallback."""
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return None
    try:
        from google import genai  # type: ignore[import-not-found]
    except ImportError:
        return None

    client = genai.Client(api_key=api_key)
    prompt = (
        "Extract EN 10204 3.1 / EN 10168 Mill Test Certificate fields as strict JSON with keys: "
        "trader_name, works_name (A01), works_address (A02), heat_cast_number_b07 (B07), "
        "alloy_grade_b02 (B02), chemical_composition_c71_c92 (object). Return JSON only.\n\n"
        f"{text[:12000]}"
    )
    response = client.models.generate_content(model=model_name, contents=prompt)
    raw = (response.text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL)
    return json.loads(raw)


def trace_mtc_document(
    mtc_path: Path,
    *,
    arbitrage_decision: ArbitrageDecision,
    trader_name_hint: Optional[str] = None,
    operator_country_hint: Optional[str] = None,
    force: bool = False,
    use_llm_fallback: bool = False,
    gemini_model: str = "gemini-2.5-flash-lite",
) -> InstallationProvenance:
    """Traces physical producing works from an EN 10204 3.1 MTC with arbitrage ROI gating."""
    if arbitrage_decision != ArbitrageDecision.PURSUE_O3CI_ACTUAL and not force:
        raise MTCGateBlockedError(
            f"MTC trace gated: cluster decision is {arbitrage_decision.value} (sub-breakeven). "
            f"Pass --force to override ROI gate."
        )

    file_sha = compute_file_sha256(mtc_path)
    text, engine = _read_document_text(mtc_path)
    fields = _regex_extract_mtc_fields(text)

    missing_core = not (fields["works_name"] and fields["heat_cast_number_b07"] and fields["alloy_grade_b02"])
    if missing_core and use_llm_fallback:
        llm_fields = _gemini_flash_lite_fallback(text, model_name=gemini_model)
        if llm_fields:
            for k, v in llm_fields.items():
                if v and not fields.get(k):
                    fields[k] = v
            engine = "GEMINI_FLASH_LITE"

    return InstallationProvenance(
        trader_name=(fields["trader_name"] or trader_name_hint),  # type: ignore[arg-type]
        works_name=fields["works_name"],  # type: ignore[arg-type]
        works_address=fields["works_address"],  # type: ignore[arg-type]
        heat_cast_number_b07=fields["heat_cast_number_b07"],  # type: ignore[arg-type]
        alloy_grade_b02=fields["alloy_grade_b02"],  # type: ignore[arg-type]
        chemical_composition_c71_c92=fields["chemical_composition_c71_c92"],  # type: ignore[arg-type]
        operator_country=operator_country_hint,
        mtc_evidence_sha256=file_sha,
        extraction_engine=engine,  # type: ignore[arg-type]
    )
