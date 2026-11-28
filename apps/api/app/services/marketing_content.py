"""Deterministic marketing copy built only from tenant-owned data."""

import re
import unicodedata
from decimal import Decimal

from ..models import Client
from ..models_marketing import MarketingBrandKit, MarketingPromotion
from ..models_restaurant import MenuProduct


def _price(value: Decimal | None, currency: str | None) -> str:
    if value is None:
        return ""
    code = (currency or "PEN").upper()
    symbol = {"PEN": "S/", "USD": "$", "EUR": "€"}.get(code, code)
    return f"{symbol} {Decimal(value):.2f}"


def _hashtag(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    words = re.findall(r"[A-Za-z0-9]+", normalized)
    return "".join(word[:1].upper() + word[1:] for word in words)


def _hashtags(client: Client, promotion: MarketingPromotion | None, product: MenuProduct | None) -> str:
    values = [client.name]
    if promotion:
        values.append(promotion.title)
    if product:
        values.append(product.name)
    tags: list[str] = []
    for value in values:
        tag = _hashtag(value)
        if tag and tag not in tags:
            tags.append(tag)
    return " ".join(f"#{tag}" for tag in tags[:5])


def deterministic_post_proposal(
    client: Client,
    promotion: MarketingPromotion | None,
    product: MenuProduct | None,
    kit: MarketingBrandKit,
) -> dict[str, str]:
    """Prepare editable copy without adding facts absent from the database."""

    title = (promotion.title if promotion else product.name if product else "").strip()
    parts: list[str] = []
    if promotion and promotion.description.strip():
        parts.append(promotion.description.strip())
    if product and product.name.strip() and product.name.strip() not in parts and product.name.strip() != title:
        parts.append(f"Producto: {product.name.strip()}")
    if promotion and promotion.price_promotional is not None:
        parts.append(f"Precio promocional: {_price(promotion.price_promotional, getattr(client, 'restaurant_currency', None))}")
    elif promotion and promotion.price_normal is not None:
        parts.append(f"Precio: {_price(promotion.price_normal, getattr(client, 'restaurant_currency', None))}")
    elif product and product.price is not None:
        parts.append(f"Precio: {_price(product.price, getattr(client, 'restaurant_currency', None))}")
    if promotion and promotion.terms.strip():
        parts.append(f"Condiciones: {promotion.terms.strip()}")

    cta = (promotion.cta if promotion else "").strip() or kit.default_cta.strip()
    if not cta and kit.whatsapp.strip():
        cta = "Escríbenos por WhatsApp"
    return {
        "internal_title": title,
        "copy": "\n".join(parts),
        "cta": cta,
        "hashtags": _hashtags(client, promotion, product),
    }
