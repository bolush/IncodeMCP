"""Сборка поставки для клиента: dist/IncodeMCP-<версия>.zip.

    proxy\\.venv\\Scripts\\python.exe tools/make_release.py --cfe ext/build/IncodeMCP.cfe   сначала: принять новый файл расширения
    proxy\\.venv\\Scripts\\python.exe tools/make_release.py                                 собрать архив

В архиве: расширение, установщик, примеры публикации, пакеты прокси и бота, документы, пример настроек.
Сборка останавливается, если версии в частях разные или файл расширения собран не из текущих исходников.
"""
import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CFE = ROOT / "ext" / "IncodeMCP.cfe"
STAMP = ROOT / "ext" / "IncodeMCP.cfe.src"  # отпечаток исходников, из которых собран файл расширения
CLIENT_DOCS = ["install.md", "security.md", "gateway.md", "limits.md", "compatibility.md", "licenses.md", "profiles.md", "clients"]
SECRET = re.compile(r"(PASSWORD|TOKEN|API_KEY)=[^\s<.]|BEGIN (RSA )?PRIVATE KEY|sk-[A-Za-z0-9]{20}")


def sources_hash() -> str:
    digest = hashlib.sha256()
    for path in sorted((ROOT / "ext" / "src").rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(ROOT).as_posix().encode())
            digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def find(path: str, pattern: str) -> str:
    match = re.search(pattern, (ROOT / path).read_text(encoding="utf-8-sig"))
    if not match:
        raise SystemExit(f"Не найдена версия в {path}")
    return match.group(1)


def version() -> str:
    found = {
        "ext/src/Configuration.xml": find("ext/src/Configuration.xml", r"<Version>([\d.]+)</Version>"),
        "imcp_Ядро": find("ext/src/CommonModules/imcp_Ядро/Ext/Module.bsl", r"Функция ВерсияРасширения\(\)[^\"]+\"([\d.]+)\""),
        "proxy/pyproject.toml": find("proxy/pyproject.toml", r'(?m)^version = "([\d.]+)"'),
        "incode_mcp/__init__.py": find("proxy/incode_mcp/__init__.py", r'__version__ = "([\d.]+)"'),
        "bot/pyproject.toml": find("bot/pyproject.toml", r'(?m)^version = "([\d.]+)"'),
    }
    if len(set(found.values())) != 1:
        raise SystemExit("Версии разные: " + ", ".join(f"{name} {value}" for name, value in found.items()))
    return found["proxy/pyproject.toml"]


def wheel(source: Path, target: Path, profiles: bool = False) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        copy = Path(temporary) / source.name
        shutil.copytree(source, copy, ignore=shutil.ignore_patterns(".venv", "__pycache__", "*.egg-info", "build", "*.env", ".env*"))
        if profiles:
            shutil.copytree(ROOT / "profiles", copy / "incode_mcp" / "profiles_data")
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--quiet", "--wheel-dir", str(target), str(copy)], check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Сборка поставки Incode MCP")
    parser.add_argument("--cfe", help="принять новый файл расширения, собранный из текущих исходников")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.cfe:
        shutil.copyfile(args.cfe, CFE)
        STAMP.write_text(sources_hash() + "\n", encoding="ascii", newline="\n")
        print(f"Принят {CFE.name}, {CFE.stat().st_size} байт")
        return 0

    number = version()
    if not STAMP.exists() or STAMP.read_text(encoding="ascii").strip() != sources_hash():
        raise SystemExit("ext/IncodeMCP.cfe собран не из текущих исходников: ext/build.ps1 load и dump, затем этот скрипт с --cfe")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        kit = Path(temporary) / f"IncodeMCP-{number}"
        (kit / "ext").mkdir(parents=True)
        for name in ("IncodeMCP.cfe", "install.ps1"):
            shutil.copyfile(ROOT / "ext" / name, kit / "ext" / name)
        shutil.copytree(ROOT / "ext" / "publish", kit / "ext" / "publish")
        (kit / "tools").mkdir()
        shutil.copyfile(ROOT / "tools" / "base_check.py", kit / "tools" / "base_check.py")
        shutil.copyfile(ROOT / ".env.example", kit / ".env.example")
        (kit / "docs").mkdir()
        for name in CLIENT_DOCS:
            source = ROOT / "docs" / name
            (shutil.copytree if source.is_dir() else shutil.copyfile)(source, kit / "docs" / name)
        (kit / "packages").mkdir()
        wheel(ROOT / "proxy", kit / "packages", profiles=True)
        wheel(ROOT / "bot", kit / "packages")

        files = [path for path in sorted(kit.rglob("*")) if path.is_file()]
        for path in files:
            if path.suffix in (".md", ".ps1", ".py", ".example") and (found := SECRET.search(path.read_text(encoding="utf-8-sig"))):
                raise SystemExit(f"Похоже на секрет в {path.relative_to(kit)}: {found.group(0)[:20]}")
        archive = dist / f"IncodeMCP-{number}.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as target:
            for path in files:
                target.write(path, path.relative_to(kit.parent).as_posix())
    print(f"Готово: {archive}, файлов {len(files)}, {archive.stat().st_size // 1024} КБ")
    print("SHA-256:", hashlib.sha256(archive.read_bytes()).hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(main())
