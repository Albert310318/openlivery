"""Tenant-scoped marketing creative generation using an agency-owned key."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass

import httpx

from ..config import get_settings
from ..models import Client
from ..models_marketing import MarketingBrandKit, MarketingPromotion
from ..models_restaurant import MenuProduct
from .ai import _safe_provider_error, chat_completion
from .file_validation import verified_image_mime


class MarketingAIError(Exception):
    def __init__(self, public_message: str):
        super().__init__(public_message)
        self.public_message = public_message


@dataclass(frozen=True)
class GeneratedCreative:
    internal_title: str
    copy: str
    cta: str
    hashtags: str
    image: bytes
    mime_type: str = "image/png"


def _facts(client: Client, promotion: MarketingPromotion | None, product: MenuProduct | None, kit: MarketingBrandKit) -> dict:
    facts: dict[str, object] = {
        "business_name": client.name,
        "business_description": client.description or "",
        "brand_style": kit.visual_style,
        "brand_colors": [kit.primary_color, kit.secondary_color, kit.accent_color],
        "default_cta": kit.default_cta,
    }
    if product:
        facts["product"] = {"name": product.name, "description": product.description, "price": str(product.price)}
    if promotion:
        facts["promotion"] = {
            "title": promotion.title, "description": promotion.description,
            "normal_price": str(promotion.price_normal) if promotion.price_normal is not None else None,
            "promotional_price": str(promotion.price_promotional) if promotion.price_promotional is not None else None,
            "terms": promotion.terms, "cta": promotion.cta,
        }
    return facts


def _image_size(format_name: str) -> str:
    # OpenAI produces these native canvases. Portrait results are later shown
    # with the requested safe-area preview; no unsupported size is sent upstream.
    return {"1080x1080": "1024x1024", "1080x1350": "1024x1536", "1080x1920": "1024x1536"}[format_name]


async def generate_marketing_creative(
    *, base_url: str, api_key: str, client: Client, promotion: MarketingPromotion | None,
    product: MenuProduct | None, kit: MarketingBrandKit, idea: str, format_name: str, creative_style: str,
) -> GeneratedCreative:
    settings = get_settings()
    facts = _facts(client, promotion, product, kit)
    facts_json = json.dumps(facts, ensure_ascii=False)
    instruction = (
        "Devuelve solo JSON válido con las claves internal_title, copy, cta y hashtags. "
        "Usa exclusivamente los HECHOS proporcionados. No inventes productos, precios, descuentos, "
        "vigencias, direcciones ni beneficios. Hashtags debe ser una cadena y copy debe estar en español."
    )
    completion = await chat_completion(
        "openai", base_url, api_key, settings.marketing_copy_model,
        [{"role": "system", "content": instruction}, {"role": "user", "content": f"IDEA: {idea}\nESTILO: {creative_style}\nHECHOS: {facts_json}"}],
        temperature=0.4, max_tokens=700,
    )
    try:
        raw = completion.text.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0]
        copy_data = json.loads(raw)
        values = {key: str(copy_data.get(key) or "").strip() for key in ("internal_title", "copy", "cta", "hashtags")}
    except (ValueError, TypeError, AttributeError) as exc:
        raise MarketingAIError("El proveedor no devolvió una propuesta editable válida.") from exc
    if not values["internal_title"] or not values["copy"]:
        raise MarketingAIError("El proveedor devolvió una propuesta incompleta.")

    logo_instruction = ""
    if kit.logo_data:
        logo_instruction = " Usa el archivo de logo suministrado y consérvalo reconocible; no inventes ni reemplaces su marca."
    image_prompt = (
        f"Crea una fotografía publicitaria profesional, sin precios, porcentajes, texto, letras, marcas de agua ni logos inventados. "
        f"Idea solicitada: {idea}. Estilo creativo solicitado: {creative_style}. Identidad visual y hechos permitidos: {facts_json}. "
        f"La imagen debe representar únicamente el producto o promoción descritos y dejar composición limpia para redes sociales.{logo_instruction}"
    )
    try:
        async with httpx.AsyncClient(timeout=180, follow_redirects=False) as http:
            headers = {"Authorization": f"Bearer {api_key}"}
            image_options = {"model": settings.marketing_image_model, "prompt": image_prompt, "size": _image_size(format_name), "quality": "medium", "output_format": "png"}
            if kit.logo_data:
                response = await http.post(
                    f"{base_url.rstrip('/')}/images/edits", headers=headers, data=image_options,
                    files={"image": ("brand-logo", kit.logo_data, kit.logo_mime or "image/png")},
                )
            else:
                response = await http.post(
                    f"{base_url.rstrip('/')}/images/generations",
                    headers={**headers, "Content-Type": "application/json"}, json=image_options,
                )
    except httpx.HTTPError as exc:
        raise MarketingAIError("No se pudo contactar al proveedor de imágenes.") from exc
    if response.is_error:
        raise MarketingAIError(f"El proveedor de imágenes rechazó la solicitud: {_safe_provider_error(response)}")
    try:
        encoded = response.json()["data"][0]["b64_json"]
        image = base64.b64decode(encoded, validate=True)
        mime_type = verified_image_mime(image, "image/png", allowed={"image/png", "image/jpeg", "image/webp"})
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise MarketingAIError("El proveedor no devolvió una imagen válida.") from exc
    return GeneratedCreative(**values, image=image, mime_type=mime_type)
