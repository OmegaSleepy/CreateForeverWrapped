import base64
import json
from pathlib import Path
import urllib.error
import urllib.request

BASE_DIR = Path(__file__).resolve().parent
NAMES_FILE = BASE_DIR / "source/name_map.json"
CACHE_DIR = BASE_DIR / "source/skinrestorer"
OUTPUT_DIR = BASE_DIR / "skins"


def extract_skin_url(data: dict) -> str | None:
    provider = (data.get("provider") or "").strip().lower()
    if provider == "ely.by":
        return None

    # 1. Decode base64 textures payload if available
    encoded_value = (data.get("value") or {}).get("value")
    if encoded_value:
        try:
            padded = encoded_value + "=" * (-len(encoded_value) % 4)
            decoded_json = json.loads(base64.b64decode(padded).decode("utf-8"))
            skin_url = (
                decoded_json.get("textures", {})
                .get("SKIN", {})
                .get("url")
            )
            if skin_url:
                return skin_url
        except Exception as exc:
            print(f"  [warn] Failed to decode base64 texture data: {exc}")

    # 2. Fallback for direct web URLs in "argument"
    argument = (data.get("argument") or "").strip()
    if provider == "web" and argument.startswith(("http://", "https://")):
        return argument

    return None


def download_file(url: str, dest: Path) -> bool:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (SkinDownloader)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            dest.write_bytes(resp.read())
        return True
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"  [error] Failed to download {url}: {exc}")
        return False


def resolve_cache_file(uuid: str) -> Path | None:
    for candidate in (CACHE_DIR / f"{uuid}.json", CACHE_DIR / uuid):
        if candidate.is_file():
            return candidate
    return None


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    names_data = json.loads(NAMES_FILE.read_text(encoding="utf-8"))
    entries = names_data.get("names", [])

    for entry in entries:
        uuid = entry["uuid"].strip()
        username = entry.get("username", "unknown")
        cache_file = resolve_cache_file(uuid)
        out_path = OUTPUT_DIR / f"{uuid}.png"

        if not cache_file:
            print(f"[skip] {username} ({uuid}): cache file not found")
            continue

        try:
            cache_data = json.loads(cache_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"[skip] {username} ({uuid}): invalid JSON ({exc})")
            continue

        provider = (cache_data.get("provider") or "").strip().lower()
        if provider == "ely.by":
            print(f"[skip] {username} ({uuid}): provider is ely.by")
            continue

        skin_url = extract_skin_url(cache_data)
        if not skin_url:
            print(f"[skip] {username} ({uuid}): no skin URL found (provider={provider})")
            continue

        print(f"[download] {username} ({uuid}) -> {out_path.name}")
        download_file(skin_url, out_path)


if __name__ == "__main__":
    main()