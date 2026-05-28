import csv
import os
import sys
import time
from datetime import datetime
from ftplib import FTP, FTP_TLS
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import requests


SORTLY_API_BASE = os.getenv("SORTLY_API_BASE", "https://api.sortly.co")
SORTLY_SECRET_KEY = os.getenv("SORTLY_SECRET_KEY", "").strip()

PER_PAGE = int(os.getenv("SORTLY_PER_PAGE", "100"))
INCLUDE = os.getenv("SORTLY_INCLUDE", "custom_attributes,photos,options")
EXPORT_DIR = Path(os.getenv("EXPORT_DIR", "exports"))
CSV_PREFIX = os.getenv("CSV_PREFIX", "sortly-inventory")

# FTP settings
FTP_ENABLED = os.getenv("FTP_ENABLED", "true").lower() == "true"
FTP_PROTOCOL = os.getenv("FTP_PROTOCOL", "ftps").lower()  # ftp or ftps
FTP_HOST = os.getenv("FTP_HOST", "").strip()
FTP_PORT = int(os.getenv("FTP_PORT", "21"))
FTP_USERNAME = os.getenv("FTP_USERNAME", "").strip()
FTP_PASSWORD = os.getenv("FTP_PASSWORD", "").strip()
FTP_REMOTE_DIR = os.getenv("FTP_REMOTE_DIR", "/").strip()
FTP_UPLOAD_LATEST = os.getenv("FTP_UPLOAD_LATEST", "true").lower() == "true"


def require_env() -> None:
    missing = []
    if not SORTLY_SECRET_KEY:
        missing.append("SORTLY_SECRET_KEY")

    if FTP_ENABLED:
        for key, value in {
            "FTP_HOST": FTP_HOST,
            "FTP_USERNAME": FTP_USERNAME,
            "FTP_PASSWORD": FTP_PASSWORD,
        }.items():
            if not value:
                missing.append(key)

    if missing:
        raise RuntimeError("Missing required environment variables: " + ", ".join(missing))


def sortly_get_items_page(page: int) -> Dict[str, Any]:
    url = f"{SORTLY_API_BASE.rstrip('/')}/api/v1/items"
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {SORTLY_SECRET_KEY}",
    }
    params = {
        "page": page,
        "per_page": PER_PAGE,
        "include": INCLUDE,
    }

    response = requests.get(url, headers=headers, params=params, timeout=60)

    if response.status_code == 429:
        reset_seconds = int(response.headers.get("Sortly-Rate-Limit-Reset", "60"))
        wait = max(reset_seconds, 60)
        print(f"Rate limited by Sortly. Waiting {wait} seconds, then retrying page {page}.")
        time.sleep(wait)
        response = requests.get(url, headers=headers, params=params, timeout=60)

    response.raise_for_status()
    return response.json()


def extract_items(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    data = payload.get("data", [])
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and "items" in data and isinstance(data["items"], list):
        return data["items"]
    return []


def has_next_page(payload: Dict[str, Any], page: int, items_count: int) -> bool:
    # Sortly responses may include pagination metadata; handle common shapes plus a fallback.
    meta = payload.get("meta") or payload.get("pagination") or {}
    if isinstance(meta, dict):
        total_pages = meta.get("total_pages") or meta.get("pages")
        current_page = meta.get("page") or meta.get("current_page")
        if total_pages:
            try:
                return int(current_page or page) < int(total_pages)
            except (TypeError, ValueError):
                pass

        next_page = meta.get("next_page")
        if next_page:
            return True

    links = payload.get("links") or {}
    if isinstance(links, dict) and links.get("next"):
        return True

    # Fallback: if we got a full page, try the next page.
    return items_count >= PER_PAGE


def fetch_all_items() -> List[Dict[str, Any]]:
    all_items: List[Dict[str, Any]] = []
    page = 1

    while True:
        payload = sortly_get_items_page(page)
        items = extract_items(payload)
        print(f"Fetched page {page}: {len(items)} records")
        all_items.extend(items)

        if not has_next_page(payload, page, len(items)):
            break

        page += 1
        if page > 10000:
            raise RuntimeError("Stopped pagination safety loop after 10,000 pages.")

    return all_items


def custom_field_value(item: Dict[str, Any], names: Iterable[str]) -> str:
    wanted = {n.lower() for n in names}
    values = item.get("custom_attribute_values") or item.get("custom_attributes") or []

    if not isinstance(values, list):
        return ""

    for attr in values:
        if not isinstance(attr, dict):
            continue

        name = str(
            attr.get("name")
            or attr.get("attribute_name")
            or attr.get("custom_attribute_name")
            or attr.get("key")
            or ""
        ).lower()

        if name in wanted:
            value = attr.get("value")
            if value is None:
                value = attr.get("display_value")
            return "" if value is None else str(value)

    return ""


def flatten_item(item: Dict[str, Any]) -> Dict[str, Any]:
    # Add/remove columns here if your vendor/warehouse needs a specific format.
    return {
        "id": item.get("id", ""),
        "sid": item.get("sid", ""),
        "type": item.get("type", ""),
        "name": item.get("name", ""),
        "quantity": item.get("quantity", ""),
        "min_quantity": item.get("min_quantity", ""),
        "price": item.get("price", ""),
        "notes": item.get("notes", ""),
        "parent_id": item.get("parent_id", ""),
        "label_url": item.get("label_url", ""),
        "label_url_extra": item.get("label_url_extra", ""),
        "sku": item.get("sku", "") or custom_field_value(item, ["sku", "SKU"]),
        "created_at": item.get("created_at", ""),
        "updated_at": item.get("updated_at", ""),
    }


def write_csv(items: List[Dict[str, Any]]) -> Path:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    date_stamp = datetime.now().strftime("%Y-%m-%d")
    output_path = EXPORT_DIR / f"{CSV_PREFIX}-{date_stamp}.csv"

    rows = [flatten_item(item) for item in items if item.get("type") != "folder"]

    fieldnames = [
        "id",
        "sid",
        "type",
        "name",
        "sku",
        "quantity",
        "min_quantity",
        "price",
        "notes",
        "parent_id",
        "label_url",
        "label_url_extra",
        "created_at",
        "updated_at",
    ]

    with output_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    print(f"Wrote {len(rows)} item rows to {output_path}")
    return output_path


def ftp_mkdirs(ftp: FTP, remote_dir: str) -> None:
    if not remote_dir or remote_dir == "/":
        ftp.cwd("/")
        return

    parts = [p for p in remote_dir.strip("/").split("/") if p]
    ftp.cwd("/")
    for part in parts:
        try:
            ftp.mkd(part)
        except Exception:
            pass
        ftp.cwd(part)


def upload_file(local_path: Path) -> None:
    if not FTP_ENABLED:
        print("FTP upload disabled. Local CSV only.")
        return

    ftp_class = FTP_TLS if FTP_PROTOCOL == "ftps" else FTP
    ftp = ftp_class()
    ftp.connect(FTP_HOST, FTP_PORT, timeout=60)
    ftp.login(FTP_USERNAME, FTP_PASSWORD)

    if isinstance(ftp, FTP_TLS):
        ftp.prot_p()

    ftp_mkdirs(ftp, FTP_REMOTE_DIR)

    with local_path.open("rb") as f:
        ftp.storbinary(f"STOR {local_path.name}", f)

    print(f"Uploaded {local_path.name} to {FTP_REMOTE_DIR}")

    if FTP_UPLOAD_LATEST:
        latest_name = f"{CSV_PREFIX}-latest.csv"
        with local_path.open("rb") as f:
            ftp.storbinary(f"STOR {latest_name}", f)
        print(f"Uploaded {latest_name} to {FTP_REMOTE_DIR}")

    ftp.quit()


def main() -> int:
    try:
        require_env()
        items = fetch_all_items()
        csv_path = write_csv(items)
        upload_file(csv_path)
        print("Done.")
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
