"""Build the owner-local Windows bundle exclusively from screened product source."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys

def verify_tree(root):
    entries={}
    for row in (root/"SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        expected,name=row.split("  ",1)
        path=Path(name)
        if (path.is_absolute() or path.drive or ".." in path.parts or "\\" in name or name in entries
                or not (root/path).resolve().is_relative_to(root)):
            raise ValueError("Invalid path in the screened source manifest")
        content=(root/path).read_bytes()
        if sha256(content).hexdigest()!=expected:
            raise ValueError(f"The screened source bytes changed for {name}")
        entries[name]=expected
    if not {"workstation/desktop.py","workstation/engine/worker_vi.py","LICENSE"} <= entries.keys():
        raise ValueError("Screened source is missing its desktop or worker files")
    return set(entries)|{"SHA256SUMS.txt"}


def build(source, output):
    if sys.platform != "win32":
        raise ValueError("Use a Windows Python environment for this bundle")
    approved = verify_tree(source)
    output.mkdir(exist_ok=False, parents=True)
    product = output / "screened-product"
    for name in approved:
        p = Path(name)
        if any(part in {"local", "dist", ".git", "datasets"} for part in p.parts) or p.is_absolute() or ".." in p.parts:
            raise ValueError("Unexpected source path in the screened manifest")
        dest = product / p
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source / p, dest)
    subprocess.run([sys.executable, "-B", str(product / "workstation/build_web.py")], check=True)
    cwd = Path(__file__).resolve().parent
    research = product / "research/principal/mahasutra"
    modules = [product / "workstation", product / "workstation/engine", research / "src",
               *(research / folder / "src" for folder in ("directive_ii", "directive_iv", "directive_v"))]
    args = [sys.executable, "-B", "-m", "PyInstaller", "--noconfirm", "--onedir", "--console", "--noupx",
            "--name", "SwaraLipi", "--distpath", str(output / "dist"), "--workpath", str(output / "build"),
            "--specpath", str(output), "--add-data", f"{product}{os.pathsep}product",
            "--hidden-import", "worker_vi", "--collect-all", "webview", "--collect-all", "pythonnet",
            "--collect-all", "clr_loader"]
    for folder in modules:
        args.extend(("--paths", str(folder)))
    args.append(str(cwd / "windows_entry.py"))
    subprocess.run(args, cwd=output, check=True, timeout=240)
    distribution = output / "dist/SwaraLipi"
    shutil.copyfile(product / "THIRD_PARTY_NOTICES", distribution / "THIRD_PARTY_NOTICES.txt")
    shutil.copyfile(product / "LICENSE", distribution / "LICENSE.txt")
    shutil.copyfile(product / "NOTICE", distribution / "NOTICE.txt")
    items = sorted(p for p in distribution.rglob("*") if p.is_file())
    with (distribution / "SHA256SUMS.txt").open("x", encoding="utf-8", newline="\n") as manifest:
        for item in items:
            manifest.write(f"{sha256(item.read_bytes()).hexdigest()}  {item.relative_to(distribution).as_posix()}\n")
    print(f"Windows distribution: {distribution} ({len(items)} hash-checked entries)")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path)
    a = cli.parse_args()
    build(a.source.resolve(), a.output.resolve())
