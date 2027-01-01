from pathlib import Path
import shutil
import zipfile

# --- Configuration ---
MODS_DIR = Path("/home/martin/.var/app/org.prismlauncher.PrismLauncher/data/PrismLauncher/instances/Create_Endgame_testing/minecraft/mods")  # Folder containing .jar mods
BASE_DIR = Path("source/1.21.1-Template")  # Base folder (never overwritten)
OUTPUT_DIR = Path("output/combined_resources")  # Destination folder

TARGET_FOLDERS = {"models", "textures", "lang"}


def copy_base_folder(base_dir: Path, output_dir: Path) -> None:
    """Copies base_dir into output_dir without overwriting existing files."""
    if not base_dir.exists():
        print(f"Base folder '{base_dir}' not found. Skipping base copy.")
        return

    for src_path in base_dir.rglob("*"):
        if src_path.is_file():
            rel_path = src_path.relative_to(base_dir)
            dest_path = output_dir / rel_path
            if not dest_path.exists():
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_path, dest_path)


def is_target_resource(member_name: str) -> bool:
    """Checks if a zip member is inside a models, textures, or lang folder."""
    parts = [p for p in Path(member_name).parts if p not in ("", ".")]
    if not parts or member_name.endswith("/"):
        return False

    # Standard mod layout: assets/<namespace>/<models|textures|lang>/...
    if len(parts) >= 3 and parts[0] == "assets" and parts[2] in TARGET_FOLDERS:
        return True

    # Fallback layout: <models|textures|lang>/...
    if parts[0] in TARGET_FOLDERS:
        return True

    return False


def extract_mod_resources(jar_path: Path, output_dir: Path) -> int:
    """Extracts matching resources from a .jar without touching existing files."""
    extracted_count = 0

    try:
        with zipfile.ZipFile(jar_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir() or not is_target_resource(info.filename):
                    continue

                rel_path = Path(info.filename)
                dest_path = output_dir / rel_path

                # Never overwrite files already present (such as from BASE_DIR)
                if dest_path.exists():
                    continue

                dest_path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(dest_path, "wb") as dst:
                    shutil.copyfileobj(src, dst)

                extracted_count += 1
    except zipfile.BadZipFile:
        print(f"Warning: Skipping '{jar_path.name}' (not a valid zip/jar archive).")

    return extracted_count


def main() -> None:
    if not MODS_DIR.exists():
        print(f"Error: Mods folder '{MODS_DIR}' does not exist.")
        return

    output_dir = OUTPUT_DIR
    output_dir.mkdir(parents=True, exist_ok=True)

    print("Copying base folder...")
    copy_base_folder(BASE_DIR, output_dir)

    jar_files = sorted(MODS_DIR.glob("*.jar"))
    if not jar_files:
        print(f"No .jar files found in '{MODS_DIR}'.")
        return

    total_files = 0
    for jar_path in jar_files:
        count = extract_mod_resources(jar_path, output_dir)
        total_files += count
        print(f"  {jar_path.name}: extracted {count} files")

    print(f"Done. {total_files} resource files added to '{output_dir}'.")


if __name__ == "__main__":
    main()