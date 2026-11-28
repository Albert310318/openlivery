"""Provider seams for Marketing integrations.

There is intentionally no network call here yet.  Keeping these interfaces
small lets a future image or social provider be added without putting tokens in
the frontend or coupling commercial data to generated pixels.
"""

from dataclasses import dataclass
from typing import Protocol


class ImageGenerationProvider(Protocol):
    async def generate(self, image: bytes, mime_type: str, mode: str, prompt: str) -> tuple[bytes, str]: ...


class SocialPublishingProvider(Protocol):
    async def publish(self, network: str, image: bytes | None, copy: str) -> str: ...


@dataclass(frozen=True)
class ProviderAvailability:
    configured: bool = False
    name: str = "not_configured"


IMAGE_PROVIDER = ProviderAvailability()
SOCIAL_PROVIDER = ProviderAvailability()
