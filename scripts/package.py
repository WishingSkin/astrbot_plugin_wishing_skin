"""Build a cross-platform AstrBot-compatible plugin ZIP using POSIX forward slashes."""

from pathlib import Path
import sys
import zipfile

PLUGIN_NAME = "astrbot_plugin_wishing_skin"
ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist"
OUTPUT_ZIP = DIST_DIR / f"{PLUGIN_NAME}.zip"

ROOT_FILES = (
    "main.py",
    "metadata.yaml",
    "_conf_schema.json",
    "requirements.txt",
    "README.md",
    "LICENSE",
    "NOTICE",
)


def collect_files(root: Path = ROOT) -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []
    for name in ROOT_FILES:
        src = root / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing required plugin file: {src}")
        items.append((src, f"{PLUGIN_NAME}/{name}"))

    pkg_dir = root / "wishing_skin"
    if not pkg_dir.is_dir():
        raise FileNotFoundError(f"Missing package directory: {pkg_dir}")
    for path in sorted(pkg_dir.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(root).as_posix()
        items.append((path, f"{PLUGIN_NAME}/{rel}"))
    return items


def build_zip(output_path: Path = OUTPUT_ZIP, root: Path = ROOT) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    items = collect_files(root)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for src, arcname in items:
            # arcname always uses POSIX forward slashes for Linux/Docker/macOS/Windows parity.
            zf.write(src, arcname=arcname)
    return output_path


def main() -> int:
    out = build_zip()
    print(f"Built {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
