#!/usr/bin/env python3
"""Fetch the complete Mesh Spirits inscription list from the Satflow API."""

from __future__ import annotations

import getpass
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


BASE_URL = "https://api.satflow.com/v1"
COLLECTION_ID = "meshspirit"
PAGE_SIZE = 1000
MAX_WORKERS = 4
OUTPUT = Path(__file__).with_name("inscriptions.json")


class SatflowError(RuntimeError):
    pass


def get_json(path: str, api_key: str, params: dict[str, str] | None = None) -> dict:
    url = f"{BASE_URL}{path}"
    if params:
        url += "?" + urlencode(params)
    request = Request(
        url,
        headers={"x-api-key": api_key, "accept": "application/json"},
    )
    for attempt in range(5):
        try:
            with urlopen(request, timeout=45) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            if exc.code == 429 or 500 <= exc.code < 600:
                time.sleep(min(2**attempt, 20))
                continue
            raise SatflowError(f"Satflow returned HTTP {exc.code}: {detail}") from exc
        except (URLError, TimeoutError) as exc:
            if attempt == 4:
                raise SatflowError(f"Network request failed: {exc}") from exc
            time.sleep(min(2**attempt, 20))
    raise SatflowError("Satflow request failed after retries")


def fetch_all_ids(api_key: str) -> list[str]:
    ids: list[str] = []
    cursor = 0
    while True:
        result = get_json(
            "/collection/inscription-ids",
            api_key,
            {
                "collection_id": COLLECTION_ID,
                "cursor": str(cursor),
                "limit": str(PAGE_SIZE),
                "sort": "asc",
            },
        )
        data = result.get("data", {})
        page = data.get("inscriptionIds")
        if not result.get("success") or not isinstance(page, list):
            raise SatflowError(f"Unexpected ID-list response: {result}")
        ids.extend(str(value) for value in page)
        print(f"Fetched {len(ids)} inscription IDs…", file=sys.stderr)
        next_cursor = data.get("nextCursor")
        if next_cursor is None:
            break
        if not page or int(next_cursor) <= cursor:
            raise SatflowError("Pagination stopped making progress")
        cursor = int(next_cursor)
    if not ids:
        raise SatflowError("Satflow returned no inscription IDs")
    if len(ids) != len(set(ids)):
        raise SatflowError("Satflow returned duplicate inscription IDs")
    return ids


def fetch_number(inscription_id: str, api_key: str) -> tuple[str, int]:
    result = get_json("/item", api_key, {"inscriptionId": inscription_id})
    data = result.get("data", result)
    meta = data.get("meta") if isinstance(data, dict) else None
    name = meta.get("name") if isinstance(meta, dict) else None
    match = re.search(r"#\s*(\d+)\s*$", str(name or ""))
    if not match:
        raise SatflowError(
            f"Could not read the collection number from {inscription_id}: {name!r}"
        )
    return inscription_id, int(match.group(1))


def main() -> int:
    api_key = getpass.getpass("Satflow API key (input hidden): ").strip()
    if not api_key:
        print("No API key entered; no files were changed.", file=sys.stderr)
        return 2

    try:
        ids = fetch_all_ids(api_key)
        print(f"Resolving collection numbers for {len(ids)} inscriptions…", file=sys.stderr)
        numbered: dict[str, int] = {}
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futures = {pool.submit(fetch_number, inscription_id, api_key): inscription_id for inscription_id in ids}
            for done, future in enumerate(as_completed(futures), start=1):
                inscription_id, number = future.result()
                numbered[inscription_id] = number
                if done % 250 == 0 or done == len(ids):
                    print(f"Resolved {done}/{len(ids)} collection numbers…", file=sys.stderr)

        numbers = list(numbered.values())
        if len(set(numbers)) != len(numbers):
            raise SatflowError("Collection numbers are not unique; refusing to write output")
        records = [
            {"id": inscription_id, "meta": {"name": f"mesh spirits #{number}"}}
            for inscription_id, number in sorted(numbered.items(), key=lambda item: item[1])
        ]
        temp_output = OUTPUT.with_suffix(".json.tmp")
        temp_output.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp_output.replace(OUTPUT)
        print(f"Saved {len(records)} records to {OUTPUT}")
        print(f"Collection number range: #{min(numbers)}–#{max(numbers)}")
        return 0
    except (SatflowError, OSError, ValueError, KeyError) as exc:
        print(f"Error: {exc}\nNo partial inscriptions.json was written.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
