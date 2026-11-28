"""Dependency-free validation for untrusted uploads."""

from fastapi import HTTPException


IMAGE_SIGNATURES = {
    "image/jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
    "image/png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/webp": lambda data: len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP",
    "image/gif": lambda data: data.startswith((b"GIF87a", b"GIF89a")),
}


def verified_image_mime(data: bytes, declared_mime: str | None, *, allowed: set[str]) -> str:
    declared = (declared_mime or "").split(";", 1)[0].strip().lower()
    detected = next((mime for mime, matches in IMAGE_SIGNATURES.items() if matches(data)), None)
    if not detected or detected not in allowed:
        raise HTTPException(status_code=422, detail="El contenido del archivo no es una imagen admitida")
    if declared and declared != detected:
        raise HTTPException(status_code=422, detail="El contenido del archivo no coincide con su formato declarado")
    return detected


def require_pdf_signature(data: bytes) -> None:
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=422, detail="El contenido del archivo no es un PDF válido")

