import asyncio
import base64
import json

import pytest

from app.services.stationery_vision import (
    Legibility,
    StationeryVisionError,
    commercial_quantity_units,
    extract_stationery_list,
)


# A tiny synthetic PNG-like payload is sufficient because provider calls are
# replaced by a deterministic fake; the test verifies transport construction.
SYNTHETIC_PHOTO = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


@pytest.mark.parametrize(("quantity", "presentation", "expected"), [
    (2, "docenas", 24),
    (25, "unidades", 25),
    (2, "gruesas", 288),
    (1, "1/2 gruesa", 72),
    (1, "1/4 de gruesa", 36),
])
def test_commercial_presentations_have_their_explicit_unit_equivalent(quantity, presentation, expected):
    assert commercial_quantity_units(quantity, presentation) == expected


def provider_response(payload):
    return {
        "output": [{
            "type": "message",
            "content": [{"type": "output_text", "text": json.dumps(payload)}],
        }]
    }


def test_extracts_readable_and_partial_handwritten_lines_without_guessing():
    captured = {}

    async def fake_post(url, headers, payload):
        captured.update(url=url, headers=headers, payload=payload)
        return provider_response({
            "lines": [
                {
                    "line_number": 1,
                    "original_text": "2 cuadernos cuadriculados Loro A4",
                    "quantity": 2,
                    "description": "cuadernos cuadriculados",
                    "brand": "Loro",
                    "presentation": "A4",
                    "code_hint": None,
                    "legibility": "readable",
                    "illegible_fragments": [],
                    "ambiguities": [],
                    "needs_review": False,
                },
                {
                    "line_number": 2,
                    "original_text": "? lapiz neg... Faber",
                    "quantity": None,
                    "description": "lapiz",
                    "brand": "Faber",
                    "presentation": None,
                    "code_hint": None,
                    "legibility": "partial",
                    "illegible_fragments": ["neg..."],
                    "ambiguities": ["lápiz negro", "lápiz neón"],
                    "needs_review": True,
                },
            ],
            "document_warnings": ["La segunda línea requiere revisión."],
            "partially_legible": True,
        })

    result = asyncio.run(extract_stationery_list(
        base_url="https://api.openai.test/v1",
        api_key="tenant-secret",
        model="vision-model",
        image=SYNTHETIC_PHOTO,
        content_type="image/png",
        post_json=fake_post,
    ))

    assert result.lines[0].quantity == 2
    assert result.lines[0].brand == "Loro"
    assert result.lines[1].quantity is None
    assert result.lines[1].needs_review is True
    assert result.lines[1].original_text == "? lapiz neg... Faber"
    assert result.lines[1].legibility is Legibility.PARTIAL
    assert captured["url"] == "https://api.openai.test/v1/responses"
    assert captured["headers"]["Authorization"] == "Bearer tenant-secret"
    image_part = captured["payload"]["input"][0]["content"][1]
    assert image_part["image_url"].startswith("data:image/png;base64,")
    assert captured["payload"]["text"]["format"]["strict"] is True


def test_preserves_explicit_code_and_abbreviation_for_catalog_lookup():
    async def fake_post(_url, _headers, _payload):
        return provider_response({
            "lines": [{
                "line_number": 1,
                "original_text": "3 DOC colores x12 COD CL-009",
                "quantity": 3,
                "description": "colores x12",
                "brand": None,
                "presentation": "DOC",
                "code_hint": "CL-009",
                "legibility": "readable",
                "illegible_fragments": [],
                "ambiguities": [],
                "needs_review": False,
            }],
            "document_warnings": [],
            "partially_legible": False,
        })

    result = asyncio.run(extract_stationery_list(
        base_url="https://example.test/v1", api_key="key", model="vision",
        image=SYNTHETIC_PHOTO, content_type="image/png", post_json=fake_post,
    ))
    line = result.lines[0]
    assert (line.code_hint, line.presentation, line.quantity) == ("CL-009", "DOC", 3)


def test_accepts_fully_unreadable_line_only_without_invented_fields():
    async def fake_post(_url, _headers, _payload):
        return provider_response({
            "lines": [{
                "line_number": 1,
                "original_text": "[ilegible]",
                "quantity": None,
                "description": None,
                "brand": None,
                "presentation": None,
                "code_hint": None,
                "legibility": "unreadable",
                "illegible_fragments": ["línea completa"],
                "ambiguities": [],
                "needs_review": True,
            }],
            "document_warnings": ["La línea no se pudo leer."],
            "partially_legible": True,
        })

    result = asyncio.run(extract_stationery_list(
        base_url="https://example.test/v1", api_key="key", model="vision",
        image=SYNTHETIC_PHOTO, content_type="image/png", post_json=fake_post,
    ))
    assert result.lines[0].description is None
    assert result.lines[0].needs_review is True


@pytest.mark.parametrize("mutation, expected", [
    ({"quantity": "2"}, "valid integer"),
    ({"needs_review": False}, "marked for review"),
    ({"legibility": "unreadable", "description": "Cuaderno"}, "cannot contain inferred"),
])
def test_rejects_unsafe_or_invented_provider_output(mutation, expected):
    line = {
        "line_number": 1,
        "original_text": "texto dudoso",
        "quantity": None,
        "description": None,
        "brand": None,
        "presentation": None,
        "code_hint": None,
        "legibility": "partial",
        "illegible_fragments": ["dudoso"],
        "ambiguities": [],
        "needs_review": True,
    }
    line.update(mutation)

    async def fake_post(_url, _headers, _payload):
        return provider_response({
            "lines": [line], "document_warnings": [], "partially_legible": True,
        })

    with pytest.raises(StationeryVisionError, match=expected):
        asyncio.run(extract_stationery_list(
            base_url="https://example.test/v1", api_key="key", model="vision",
            image=SYNTHETIC_PHOTO, content_type="image/png", post_json=fake_post,
        ))


@pytest.mark.parametrize("content_type,image", [
    ("application/pdf", SYNTHETIC_PHOTO),
    ("image/png", b""),
])
def test_rejects_unsupported_or_empty_input_before_provider_call(content_type, image):
    called = False

    async def fake_post(_url, _headers, _payload):
        nonlocal called
        called = True
        raise AssertionError("provider must not be called")

    with pytest.raises(StationeryVisionError):
        asyncio.run(extract_stationery_list(
            base_url="https://example.test/v1", api_key="key", model="vision",
            image=image, content_type=content_type, post_json=fake_post,
        ))
    assert called is False


def test_rejects_non_json_provider_text():
    async def fake_post(_url, _headers, _payload):
        return {"output_text": "Creo que dice dos cuadernos."}

    with pytest.raises(StationeryVisionError, match="structured JSON"):
        asyncio.run(extract_stationery_list(
            base_url="https://example.test/v1", api_key="key", model="vision",
            image=SYNTHETIC_PHOTO, content_type="image/png", post_json=fake_post,
        ))
