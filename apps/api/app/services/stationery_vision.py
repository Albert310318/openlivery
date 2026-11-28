"""Structured vision extraction for school-supply lists.

This module is deliberately transport- and database-independent.  A future
WhatsApp adapter may resolve tenant credentials and pass the downloaded image
bytes here, but this service neither reads messages nor queries a catalog.
"""

from __future__ import annotations

import base64
import json
import re
import unicodedata
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .ai import _safe_provider_error, extract_openai_text


MAX_IMAGE_BYTES = 20 * 1024 * 1024
SUPPORTED_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})


def commercial_quantity_units(quantity: int | None, presentation: str | None) -> int | None:
    """Return the explicit unit equivalent of a commercial presentation.

    This deliberately recognizes only the conventional quantities used by the
    stationery flow.  It does not price or choose a catalog presentation.
    """
    if quantity is None:
        return None
    if not presentation:
        return quantity
    normalized = unicodedata.normalize("NFKD", presentation).encode("ascii", "ignore").decode().casefold()
    normalized = " ".join(normalized.split())
    base = 12 if re.search(r"\b(?:docena|docenas|doc)\b", normalized) else (
        144 if re.search(r"\b(?:gruesa|gruesas|gr)\b", normalized) else (
            1 if re.search(r"\b(?:unidad|unidades|uni)\b", normalized) else None
        )
    )
    if base is None:
        return quantity
    fraction = re.search(r"\b(\d+)\s*/\s*(\d+)\b", normalized)
    if fraction:
        numerator, denominator = (int(value) for value in fraction.groups())
        if denominator and (base * numerator) % denominator == 0:
            return quantity * base * numerator // denominator
        return quantity
    return quantity * base


class StationeryVisionError(ValueError):
    """Raised when an image or provider result cannot be processed safely."""


class Legibility(StrEnum):
    READABLE = "readable"
    PARTIAL = "partial"
    UNREADABLE = "unreadable"


class ExtractedStationeryLine(BaseModel):
    """A transcription, not a catalog match or a price-bearing product."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    line_number: int = Field(ge=1)
    original_text: str = Field(min_length=1, max_length=1_000)
    quantity: int | None = Field(default=None, ge=1, le=100_000)
    unit_equivalent: int | None = Field(default=None, ge=1, le=100_000)
    description: str | None = Field(default=None, min_length=1, max_length=500)
    brand: str | None = Field(default=None, min_length=1, max_length=200)
    presentation: str | None = Field(default=None, min_length=1, max_length=200)
    code_hint: str | None = Field(default=None, min_length=1, max_length=200)
    legibility: Legibility
    illegible_fragments: list[str] = Field(default_factory=list, max_length=50)
    ambiguities: list[str] = Field(default_factory=list, max_length=50)
    needs_review: bool

    @field_validator("legibility", mode="before")
    @classmethod
    def parse_json_legibility(cls, value: object) -> Legibility:
        """Accept the schema's JSON string without relaxing other strict fields."""
        if isinstance(value, Legibility):
            return value
        if isinstance(value, str):
            try:
                return Legibility(value)
            except ValueError:
                pass
        raise ValueError("invalid legibility value")

    @model_validator(mode="after")
    def enforce_review_and_no_guesses(self) -> "ExtractedStationeryLine":
        # Keep quantity as written (e.g. 2 docenas) while retaining its
        # explicit equivalent (24 units) for review and catalog matching.
        if self.unit_equivalent is None:
            self.unit_equivalent = commercial_quantity_units(self.quantity, self.presentation)
        uncertain = (
            self.legibility is not Legibility.READABLE
            or self.description is None
            or bool(self.illegible_fragments)
            or bool(self.ambiguities)
        )
        if uncertain and not self.needs_review:
            raise ValueError("uncertain lines must be marked for review")
        if self.legibility is Legibility.UNREADABLE:
            extracted = (self.quantity, self.description, self.brand, self.presentation, self.code_hint)
            if any(value is not None for value in extracted):
                raise ValueError("unreadable lines cannot contain inferred product fields")
        return self


class StationeryListExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    lines: list[ExtractedStationeryLine] = Field(default_factory=list, max_length=1_000)
    document_warnings: list[str] = Field(default_factory=list, max_length=100)
    partially_legible: bool

    @model_validator(mode="after")
    def validate_document_summary(self) -> "StationeryListExtraction":
        numbers = [line.line_number for line in self.lines]
        if len(numbers) != len(set(numbers)):
            raise ValueError("line numbers must be unique")
        has_uncertain_line = any(line.needs_review for line in self.lines)
        if has_uncertain_line and not self.partially_legible:
            raise ValueError("documents with review lines must be partially_legible")
        return self


VISION_INSTRUCTIONS = """You transcribe school-supply lists from photographs.
Return only JSON matching the supplied schema. Return product-request lines
only: ignore document titles, school names, dates, student/parent data,
signatures, headings and other non-product text. Preserve every requested
product line in original_text, including spelling, abbreviations and
uncertainty. Extract a
quantity, description, brand, presentation or code_hint only when explicitly
visible on that same line. Keep validated commercial abbreviations literally
(for example DOC, UNI and GR) in presentation; do not expand or invent other
abbreviations, identify a likely product, or create a quantity. Use null when
absent. Put colour, size, model and other requested characteristics that are
not part of the product name in ambiguities only when their reading is unsure.

For unclear text, keep the visible portion in original_text, put uncertain
fragments in illegible_fragments or possible readings in ambiguities, set
legibility to partial and needs_review to true. If nothing meaningful can be
read, set legibility to unreadable, all product fields to null, and needs_review
to true. A partially readable document is still useful: return all readable and
unreadable lines in their visual order. Do not return prices or catalog matches.

Commercial presentations are explicit quantities, not product names: transcribe
"2 docenas" as quantity 2 and presentation "docenas"; "25 unidades" as
quantity 25 and presentation "unidades"; "2 gruesas" as quantity 2 and
presentation "gruesas"; and "1/4 de gruesa" as quantity 1 and presentation
"1/4 de gruesa". Keep the complete visible phrase in original_text.
"""


_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["lines", "document_warnings", "partially_legible"],
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "line_number", "original_text", "quantity", "description", "brand",
                    "presentation", "code_hint", "legibility", "illegible_fragments",
                    "ambiguities", "needs_review",
                ],
                "properties": {
                    "line_number": {"type": "integer", "minimum": 1},
                    "original_text": {"type": "string", "minLength": 1},
                    "quantity": {"anyOf": [{"type": "integer", "minimum": 1}, {"type": "null"}]},
                    "description": {"anyOf": [{"type": "string", "minLength": 1}, {"type": "null"}]},
                    "brand": {"anyOf": [{"type": "string", "minLength": 1}, {"type": "null"}]},
                    "presentation": {"anyOf": [{"type": "string", "minLength": 1}, {"type": "null"}]},
                    "code_hint": {"anyOf": [{"type": "string", "minLength": 1}, {"type": "null"}]},
                    "legibility": {"type": "string", "enum": [item.value for item in Legibility]},
                    "illegible_fragments": {"type": "array", "items": {"type": "string"}},
                    "ambiguities": {"type": "array", "items": {"type": "string"}},
                    "needs_review": {"type": "boolean"},
                },
            },
        },
        "document_warnings": {"type": "array", "items": {"type": "string"}},
        "partially_legible": {"type": "boolean"},
    },
}


PostJSON = Callable[[str, dict[str, str], dict[str, Any]], Awaitable[dict[str, Any]]]


async def _post_json(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.post(url, headers=headers, json=payload)
    except httpx.HTTPError as exc:
        raise StationeryVisionError("could not reach the vision provider") from exc
    if response.status_code >= 400:
        raise StationeryVisionError(f"vision provider rejected the request: {_safe_provider_error(response)}")
    try:
        return response.json()
    except ValueError as exc:
        raise StationeryVisionError("vision provider returned invalid JSON") from exc


def _parse_structured_text(text: str) -> StationeryListExtraction:
    raw = text.strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if len(lines) >= 3 and lines[-1].strip() == "```":
            raw = "\n".join(lines[1:-1])
            if raw.lstrip().startswith("json"):
                raw = raw.lstrip()[4:].lstrip()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StationeryVisionError("vision provider did not return structured JSON") from exc
    try:
        return StationeryListExtraction.model_validate(payload)
    except ValidationError as exc:
        raise StationeryVisionError(f"unsafe vision extraction: {exc}") from exc


async def extract_stationery_list(
    *,
    base_url: str,
    api_key: str,
    model: str,
    image: bytes,
    content_type: str,
    post_json: PostJSON = _post_json,
) -> StationeryListExtraction:
    """Transcribe an image using tenant-resolved OpenAI-compatible settings."""

    normalized_type = content_type.split(";", 1)[0].strip().lower()
    if normalized_type not in SUPPORTED_IMAGE_TYPES:
        raise StationeryVisionError("unsupported image content type")
    if not image:
        raise StationeryVisionError("image is empty")
    if len(image) > MAX_IMAGE_BYTES:
        raise StationeryVisionError("image exceeds the 20 MB safety limit")
    if not base_url.strip() or not api_key.strip() or not model.strip():
        raise StationeryVisionError("vision provider configuration is incomplete")

    data_url = f"data:{normalized_type};base64,{base64.b64encode(image).decode('ascii')}"
    payload: dict[str, Any] = {
        "model": model,
        "instructions": VISION_INSTRUCTIONS,
        "input": [{
            "role": "user",
            "content": [
                {"type": "input_text", "text": "Transcribe this school-supply list."},
                {"type": "input_image", "image_url": data_url},
            ],
        }],
        "text": {
            "format": {
                "type": "json_schema",
                "name": "stationery_list_extraction",
                "strict": True,
                "schema": _OUTPUT_SCHEMA,
            }
        },
    }
    response = await post_json(
        f"{base_url.rstrip('/')}/responses",
        {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        payload,
    )
    try:
        return _parse_structured_text(extract_openai_text(response))
    except (ValueError, KeyError, IndexError) as exc:
        if isinstance(exc, StationeryVisionError):
            raise
        raise StationeryVisionError("vision provider returned no usable extraction") from exc
