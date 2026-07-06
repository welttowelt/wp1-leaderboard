#!/usr/bin/env python3
"""Fetch the latest Wolf Pack League leaderboard from starknet.io/wp1.

starknet.io/wp1 redirects to a public Notion page. The page is client-rendered,
so the data comes from Notion's public v3 API (loadCachedPageChunkV2, no auth).
The leaderboard is a native Notion table block. This script finds the largest
table on the page (the leaderboard — the only other table is the 16-row tier
ladder), parses it, and writes JSON + CSV snapshots.

Usage:
    python3 scripts/fetch_leaderboard.py [output-dir]   # default: data/
"""

import csv
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ENTRY_URL = "https://starknet.io/wp1"
API_URL = "https://www.notion.so/api/v3/loadCachedPageChunkV2"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) wp1-leaderboard-mirror"


def resolve_page_id() -> tuple[str, str]:
    req = urllib.request.Request(ENTRY_URL, headers={"User-Agent": UA})
    with urllib.request.urlopen(req) as resp:
        final_url = resp.geturl()
    m = re.search(r"([0-9a-f]{32})", final_url)
    if not m:
        raise SystemExit(f"no Notion page id in final URL: {final_url}")
    raw = m.group(1)
    page_id = f"{raw[0:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:32]}"
    return page_id, final_url


def load_all_blocks(page_id: str) -> dict:
    blocks: dict = {}
    cursors = [{"stack": []}]
    for _ in range(20):  # safety bound on pagination
        if not cursors:
            break
        body = json.dumps({
            "page": {"id": page_id},
            "limit": 100,
            "cursor": cursors.pop(0),
            "verticalColumns": False,
        }).encode()
        req = urllib.request.Request(
            API_URL, data=body,
            headers={"Content-Type": "application/json", "User-Agent": UA},
        )
        with urllib.request.urlopen(req) as resp:
            chunk = json.load(resp)
        for bid, rec in chunk.get("recordMap", {}).get("block", {}).items():
            val = rec.get("value", {})
            blocks[bid] = val.get("value", val) if isinstance(val, dict) else {}
        cursors.extend(c for c in (chunk.get("cursors") or []) if c.get("stack"))
    return blocks


def cell_text(props: dict, col_id: str) -> str:
    segments = props.get(col_id) or []
    return "".join(seg[0] for seg in segments if isinstance(seg, list) and seg).strip()


def parse_number(text: str):
    cleaned = text.replace(",", "").strip()
    if not cleaned:
        return None
    try:
        num = float(cleaned)
        return int(num) if num == int(num) else num
    except ValueError:
        return text


def slug(header: str, index: int) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", header.lower()).strip("_")
    return s or f"col_{index}"


def extract_leaderboard(blocks: dict) -> tuple[list[dict], list[str], str]:
    tables = [b for b in blocks.values() if b.get("type") == "table"]
    if not tables:
        raise SystemExit("no table blocks found on the page")
    table = max(tables, key=lambda b: len(b.get("content", [])))
    col_order = table.get("format", {}).get("table_block_column_order", [])
    row_ids = table.get("content", [])
    rows = []
    for rid in row_ids:
        row = blocks.get(rid, {})
        if row.get("type") != "table_row":
            continue
        props = row.get("properties", {})
        rows.append([cell_text(props, cid) for cid in col_order])
    if len(rows) < 2:
        raise SystemExit(f"leaderboard table has {len(rows)} rows — expected header + data")
    headers = [slug(h, i) for i, h in enumerate(rows[0])]
    entries = []
    for rank, cells in enumerate(rows[1:], start=1):
        entry = {"rank": rank}
        for key, cell in zip(headers, cells):
            entry[key] = parse_number(cell) if key not in ("identifier", "wpl_id") else (cell or None)
        entries.append(entry)
    return entries, headers, table.get("last_edited_time", "")


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    page_id, final_url = resolve_page_id()
    blocks = load_all_blocks(page_id)
    entries, headers, table_edited = extract_leaderboard(blocks)

    snapshot = {
        "source_url": ENTRY_URL,
        "final_url": final_url,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "table_last_edited_ms": table_edited,
        "columns_note": "rank derived from table row order (the source table shows no rank column)",
        "entries": entries,
    }
    json_path = out_dir / "leaderboard-latest.json"
    json_path.write_text(json.dumps(snapshot, indent=1, ensure_ascii=False) + "\n")

    csv_path = out_dir / "leaderboard-latest.csv"
    fieldnames = ["rank"] + headers
    with csv_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(entries)

    print(f"{len(entries)} entries -> {json_path} and {csv_path}")


if __name__ == "__main__":
    main()
