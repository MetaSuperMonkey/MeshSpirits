#!/usr/bin/env python3
"""Compare each local image byte-for-byte with its reveal transaction witness."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parent
PROGRESS = ROOT / ".onchain_image_verification.progress.jsonl"
WORKERS = 3
TX_SOURCE = "https://mempool.chainquery.com/api/tx/{txid}/hex"


def read_varint(data: bytes, pos: int) -> tuple[int, int]:
    first = data[pos]
    pos += 1
    if first < 0xFD:
        return first, pos
    size = {0xFD: 2, 0xFE: 4, 0xFF: 8}[first]
    return int.from_bytes(data[pos : pos + size], "little"), pos + size


def read_varbytes(data: bytes, pos: int) -> tuple[bytes, int]:
    size, pos = read_varint(data, pos)
    end = pos + size
    if end > len(data):
        raise ValueError("transaction field exceeds payload")
    return data[pos:end], end


def transaction_witnesses(raw: bytes) -> list[list[bytes]]:
    pos = 4  # version
    segwit = pos + 1 < len(raw) and raw[pos] == 0 and raw[pos + 1] != 0
    if segwit:
        pos += 2  # marker and flag

    input_count, pos = read_varint(raw, pos)
    inputs = []
    for _ in range(input_count):
        pos += 36  # previous txid and output index
        _, pos = read_varbytes(raw, pos)  # scriptSig
        pos += 4  # sequence
        inputs.append(None)

    output_count, pos = read_varint(raw, pos)
    for _ in range(output_count):
        pos += 8  # value
        _, pos = read_varbytes(raw, pos)

    witnesses: list[list[bytes]] = [[] for _ in range(input_count)]
    if segwit:
        for index in range(input_count):
            count, pos = read_varint(raw, pos)
            for _ in range(count):
                item, pos = read_varbytes(raw, pos)
                witnesses[index].append(item)
    return witnesses


def script_instructions(script: bytes) -> list[tuple[int, bytes | None]]:
    result = []
    pos = 0
    while pos < len(script):
        opcode = script[pos]
        pos += 1
        if 1 <= opcode <= 75:
            size = opcode
        elif opcode == 0x4C:
            if pos >= len(script):
                raise ValueError("truncated PUSHDATA1")
            size = script[pos]
            pos += 1
        elif opcode == 0x4D:
            if pos + 2 > len(script):
                raise ValueError("truncated PUSHDATA2")
            size = int.from_bytes(script[pos : pos + 2], "little")
            pos += 2
        elif opcode == 0x4E:
            if pos + 4 > len(script):
                raise ValueError("truncated PUSHDATA4")
            size = int.from_bytes(script[pos : pos + 4], "little")
            pos += 4
        else:
            result.append((opcode, b"" if opcode == 0 else None))
            continue
        end = pos + size
        if end > len(script):
            raise ValueError("truncated pushed data")
        result.append((opcode, script[pos:end]))
        pos = end
    return result


def envelopes_in_script(script: bytes) -> list[tuple[str | None, bytes]]:
    ins = script_instructions(script)
    found = []
    start = 0
    while start + 2 < len(ins):
        if not (ins[start][0] == 0 and ins[start + 1][0] == 0x63 and ins[start + 2][1] == b"ord"):
            start += 1
            continue

        cursor = start + 3
        fields: list[tuple[bytes, bytes]] = []
        while cursor < len(ins) and ins[cursor][0] != 0 and ins[cursor][0] != 0x68:
            tag = ins[cursor][1]
            value = ins[cursor + 1][1] if cursor + 1 < len(ins) else None
            if tag is None or value is None:
                break
            fields.append((tag, value))
            cursor += 2

        if cursor >= len(ins) or ins[cursor][0] != 0:
            start += 1
            continue

        cursor += 1  # OP_0 separating fields from content
        body = bytearray()
        while cursor < len(ins) and ins[cursor][0] != 0x68:
            opcode, payload = ins[cursor]
            if payload is None:
                body = bytearray()
                break
            body.extend(payload)
            cursor += 1
        if cursor >= len(ins):
            start += 1
            continue

        content_type = next((value.decode("ascii", "replace") for tag, value in fields if tag == b"\x01"), None)
        found.append((content_type, bytes(body)))
        start = cursor + 1
    return found


def inscription_envelopes(txid: str) -> list[tuple[str | None, bytes]]:
    url = TX_SOURCE.format(txid=txid)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Accept": "text/plain", "Connection": "close"},
    )
    last_error = "unknown error"
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw_hex = response.read().decode("ascii").strip()
            if not re.fullmatch(r"[0-9a-fA-F]+", raw_hex) or len(raw_hex) % 2:
                raise ValueError("transaction endpoint did not return raw hex")
            raw = bytes.fromhex(raw_hex)
            witnesses = transaction_witnesses(raw)
            result = []
            for witness in witnesses:
                if len(witness) < 2:
                    continue
                # Taproot script-path witness: arguments, tapscript, control block;
                # an optional annex is last.
                end = len(witness) - 1 if witness[-1].startswith(b"\x50") else len(witness)
                if end < 2:
                    continue
                result.extend(envelopes_in_script(witness[end - 2]))
            return result
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}"
            if exc.code not in (429, 500, 502, 503, 504):
                break
            retry_after = exc.headers.get("Retry-After")
            time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else min(2**attempt, 30))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_error = str(exc)
            if attempt < 5:
                time.sleep(min(2**attempt, 30))
    raise RuntimeError(last_error)


def check_item(item: dict) -> dict:
    name = item.get("meta", {}).get("name", "")
    match = re.fullmatch(r"mesh spirits #(\d+)", name)
    if not match:
        return {"ok": False, "name": name, "error": "invalid collection name"}
    number = int(match.group(1))
    inscription_id = item.get("id", "")
    if not re.fullmatch(r"[0-9a-f]{64}i0", inscription_id):
        return {"ok": False, "number": number, "id": inscription_id, "error": "invalid inscription ID"}

    txid, index_text = inscription_id.rsplit("i", 1)
    index = int(index_text)
    try:
        envelopes = inscription_envelopes(txid)
        if index >= len(envelopes):
            return {"ok": False, "number": number, "id": inscription_id, "error": f"found only {len(envelopes)} on-chain envelopes"}
        content_type, chain_bytes = envelopes[index]
        local_path = ROOT / "img" / f"{number}.webp"
        if not local_path.is_file():
            return {"ok": False, "number": number, "id": inscription_id, "error": "local image missing"}
        local_bytes = local_path.read_bytes()
        chain_sha = hashlib.sha256(chain_bytes).hexdigest()
        local_sha = hashlib.sha256(local_bytes).hexdigest()
        return {
            "ok": chain_bytes == local_bytes,
            "source": TX_SOURCE,
            "number": number,
            "id": inscription_id,
            "content_type": content_type,
            "bytes": len(chain_bytes),
            "chain_sha256": chain_sha,
            "local_sha256": local_sha,
            **({} if chain_bytes == local_bytes else {"error": "local bytes differ from on-chain envelope"}),
        }
    except Exception as exc:  # preserve every individual failure in the report
        return {"ok": False, "source": TX_SOURCE, "number": number, "id": inscription_id, "error": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="verify only the first N inscriptions")
    args = parser.parse_args()

    items = json.loads((ROOT / "inscriptions.json").read_text(encoding="utf-8"))
    if len(items) != 4223:
        raise SystemExit(f"Expected 4,223 inscriptions, found {len(items)}")
    if len({item["id"] for item in items}) != len(items):
        raise SystemExit("Duplicate inscription IDs in inscriptions.json")
    if args.limit:
        items = items[: args.limit]

    completed = {}
    all_rows = {}
    if PROGRESS.is_file():
        for line in PROGRESS.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                all_rows[row["id"]] = row
                if row.get("ok") and row.get("source") == TX_SOURCE:
                    completed[row["id"]] = row
            except (json.JSONDecodeError, KeyError):
                continue

    remaining = [item for item in items if item["id"] not in completed]
    with PROGRESS.open("a", encoding="utf-8") as checkpoint, concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(check_item, item) for item in remaining]
        for position, future in enumerate(concurrent.futures.as_completed(futures), start=1):
            row = future.result()
            all_rows[row["id"]] = row
            if row.get("ok"):
                completed[row["id"]] = row
            checkpoint.write(json.dumps(row, ensure_ascii=False) + "\n")
            checkpoint.flush()
            if position % 100 == 0:
                print(f"verified {len(completed)}/{len(items)} (new responses {position}/{len(remaining)})", flush=True)

    results = [all_rows[item["id"]] for item in items]

    results.sort(key=lambda row: row.get("number", -1))
    matched = sum(bool(row.get("ok")) for row in results)
    failures = [row for row in results if not row.get("ok")]
    report = {
        "method": "Compare local image bytes with content extracted from the Bitcoin reveal transaction's Taproot witness",
        "source": TX_SOURCE,
        "expected": len(items),
        "exact_matches": matched,
        "mismatches_or_errors": len(failures),
        "results": results,
    }
    (ROOT / "onchain_image_verification.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if not failures and PROGRESS.exists():
        PROGRESS.unlink()
    print(json.dumps({key: report[key] for key in ("expected", "exact_matches", "mismatches_or_errors")}, indent=2))
    if failures:
        print(json.dumps(failures[:50], indent=2, ensure_ascii=False))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
