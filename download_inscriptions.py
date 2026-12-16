#!/usr/bin/env python3
"""Download Mesh Spirits inscription content under img/<collection-number>.<ext>."""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "inscriptions.json"
OUT = ROOT / "img"
BASE_URL = "https://ord.satflow.com/content/{}"
WORKERS = 8
RETRIES = 4

MIME_EXT = {
    "image/webp": ".webp",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/avif": ".avif",
    "image/svg+xml": ".svg",
    "image/bmp": ".bmp",
    "image/tiff": ".tif",
}


def verify_image_bytes(content_type: str, data: bytes) -> bool:
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime == "image/webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if mime == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if mime == "image/gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    if mime == "image/avif":
        return len(data) >= 12 and data[4:8] == b"ftyp" and b"avif" in data[8:32]
    if mime == "image/svg+xml":
        start = data.lstrip()[:512].lower()
        return b"<svg" in start
    if mime == "image/bmp":
        return data.startswith(b"BM")
    if mime == "image/tiff":
        return data.startswith((b"II*\x00", b"MM\x00*"))
    return False


def download(item: dict) -> dict:
    name = item.get("meta", {}).get("name", "")
    match = re.fullmatch(r"mesh spirits #(\d+)", name)
    if not match:
        return {"ok": False, "name": name, "error": "unexpected metadata name"}
    number = int(match.group(1))
    inscription_id = item.get("id", "")
    if not re.fullmatch(r"[0-9a-f]{64}i0", inscription_id):
        return {"ok": False, "number": number, "id": inscription_id, "error": "invalid inscription ID"}

    request = urllib.request.Request(
        BASE_URL.format(inscription_id),
        headers={"User-Agent": "MeshSpirits-archive/1.0", "Accept": "image/*"},
    )
    last_error = "unknown error"
    for attempt in range(RETRIES):
        try:
            with urllib.request.urlopen(request, timeout=40) as response:
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                data = response.read()
            extension = MIME_EXT.get(content_type)
            if extension is None or not verify_image_bytes(content_type, data):
                return {
                    "ok": False,
                    "number": number,
                    "id": inscription_id,
                    "content_type": content_type,
                    "bytes": len(data),
                    "error": "response is not a recognized image payload",
                }

            OUT.mkdir(parents=True, exist_ok=True)
            target = OUT / f"{number}{extension}"
            temporary = target.with_suffix(target.suffix + ".part")
            temporary.write_bytes(data)
            temporary.replace(target)
            return {
                "ok": True,
                "number": number,
                "id": inscription_id,
                "file": target.name,
                "content_type": content_type,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
            if attempt + 1 < RETRIES:
                time.sleep(2**attempt)
    return {"ok": False, "number": number, "id": inscription_id, "error": last_error}


def main() -> int:
    items = json.loads(SOURCE.read_text(encoding="utf-8"))
    if len(items) != 4223:
        raise SystemExit(f"Expected 4223 inscriptions, found {len(items)}")
    numbers = sorted(int(item["meta"]["name"].rsplit("#", 1)[1]) for item in items)
    if numbers != list(range(1, 4224)):
        raise SystemExit("Collection numbers are not a complete range from 1 to 4223")

    OUT.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(download, items))

    successful = [result for result in results if result["ok"]]
    failed = [result for result in results if not result["ok"]]
    if not failed:
        manifest = {
            "collection": "Mesh Spirits",
            "source": "https://ord.satflow.com/content/{inscription_id}",
            "count": len(successful),
            "items": sorted(successful, key=lambda row: row["number"]),
        }
        (OUT / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    summary = {
        "expected": len(items),
        "downloaded": len(successful),
        "failed": len(failed),
        "content_types": {},
        "failures": failed,
    }
    for result in successful:
        mime = result["content_type"]
        summary["content_types"][mime] = summary["content_types"].get(mime, 0) + 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
