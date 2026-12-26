"""Package only the two tested runtime files and documentation."""
import os
from pathlib import Path
import zipfile

root = Path(__file__).resolve().parent
dist = root / "dist"
platform = "windows-x64" if os.name == "nt" else "macos-universal"
native = "pointdesk-native.exe" if os.name == "nt" else "pointdesk-native"
with zipfile.ZipFile(dist / ("pointdesk-" + platform + ".zip"), "w", zipfile.ZIP_DEFLATED) as bundle:
    for item in (dist / "pointdesk.pyz", dist / native, root / "README.md"):
        bundle.write(item, "pointdesk/" + item.name)
