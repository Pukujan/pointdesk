"""Package the runtime, the optional desktop companion, README and license."""
import os
from pathlib import Path
import zipfile


def package(root, dist, windows):
    platform = "windows-x64" if windows else "macos-universal"
    native = "pointdesk-native.exe" if windows else "pointdesk-native"
    files = [dist / "pointdesk.pyz", dist / native]
    if windows:
        files.append(dist / "PointDesk.exe")
    else:
        app = dist / "PointDesk.app"
        if not (app / "Contents/MacOS/PointDesk").is_file():
            raise FileNotFoundError("Build PointDesk.app before packaging")
        files.extend(sorted(item for item in app.rglob("*") if item.is_file()))
    archive = dist / ("pointdesk-" + platform + ".zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for item in files:
            bundle.write(item, "pointdesk/" + item.relative_to(dist).as_posix())
        for doc in ("README.md", "LICENSE"):
            bundle.write(root / doc, "pointdesk/" + doc)
    return archive


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    package(root, root / "dist", os.name == "nt")
