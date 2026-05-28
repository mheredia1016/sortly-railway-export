import csv
import os
import sys
import time
from datetime import datetime
from ftplib import FTP, FTP_TLS
from pathlib import Path
from typing import Any, Dict, Iterable, List

import requests


SORTLY_API_BASE = os.getenv("SORTLY_API_BASE", "https://api.sortly.co")
SORTLY_SECRET_KEY = os.getenv("SORTLY_SECRET_KEY", "").strip()

PER_PAGE = int(os.getenv("SORTLY_PER_PAGE", "100"))
INCLUDE = os.getenv("SORTLY_INCLUDE", "custom_attributes,photos,options")
EXPORT_DIR = Path(os.getenv("EXPORT_DIR", "exports"))
CSV_PREFIX = os.getenv("CSV_PREFIX", "sortly-inventory")
SORTLY_FOLDER_ID = os.getenv("SORTLY_FOLDER_ID", "").strip()

# FTP settings
FTP_ENABLED = os.getenv("FTP_ENABLED", "true").lower() == "true"
FTP_PROTOCOL = os.getenv("FTP_PROTOCOL", "ftps").lower()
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

    # Optional folder filtering
    if SORTLY_FOLDER_ID:
        params["folder_id"] = SORTLY_FOLDER_ID

    response = requests.get(url, headers=headers, params=params, timeout=60)

    if response.status_code == 429:
        reset_seconds = int(response.headers.get("Sortly-Rate-Limit-Reset", "60"))
        wait = max(reset_seconds, 60)

        print(f"Rate limited. Waiting {wait} seconds...")
        time.sleep(wait)

        response = requests.get(url, headers=headers, params=params, timeout=60)

    response.raise_for_status()

    return response.json()


def extract_items(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    data = payload.get("data", [])

    if isinstance(data, list):
        return data

    if isinstance(data, dict) and "items" in data:
        return data["items"]

    return []


def has_next_page(payload: Dict[str, Any], page: int, items_count: int) -> bool:
    meta = payload.get("meta") or payload.get("pagination") or {}

    if isinstance(meta, dict):
        total_pages = meta.get("total_pages") or meta.get("pages")
        current_page = meta.get("page") or meta.get("current_page")

        if total_pages:
            try:
                return int(current_page or page) < int(total_pages)
            except Exception:
                pass

    return items_count >= PER_PAGE


def fetch_all_items() -> List[Dict[str, Any]]:
    all_items = []
    page = 1

    while True:
        payload = sortly_get_items_page(page)
        items = extract_items(payload)

        print(f"Fetched page {page}: {len(items)} records")

        all_items.extend(items)

        if not has_next_page(payload, page, len(items)):
            break

        page += 1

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
    # Customize these columns however you want
    return {
        "sku": item.get("sku", "") or custom_field_value(item, ["sku", "SKU"]),
        "name": item.get("name", ""),
        "quantity": item.get("quantity", ""),
    }


def write_csv(items: List[Dict[str, Any]]) -> Path:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)

    date_stamp = datetime.now().strftime("%Y-%m-%d")

    output_path = EXPORT_DIR / f"{CSV_PREFIX}-{date_stamp}.csv"

    rows = [flatten_item(item) for item in items if item.get("type") != "folder"]

    fieldnames = [
        "sku",
        "name",
        "quantity",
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
        print("FTP upload disabled.")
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

    print(f"Uploaded {local_path.name}")

    if FTP_UPLOAD_LATEST:
        latest_name = f"{CSV_PREFIX}-latest.csv"

        with local_path.open("rb") as f:
            ftp.storbinary(f"STOR {latest_name}", f)

        print(f"Uploaded {latest_name}")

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
