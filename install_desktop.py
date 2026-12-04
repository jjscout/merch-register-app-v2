#!/usr/bin/env python3
"""Install a per-user desktop launcher pointing to this checkout."""
import os
from pathlib import Path
import sys


def quote(value):
    value = str(value).replace("%", "%%")
    for char in ("\\", '"', "`", "$"):
        value = value.replace(char, "\\" + char)
    return '"' + value + '"'


if __name__ == "__main__":
    app = Path(__file__).resolve().with_name("tag_desk.py")
    data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    destination = data / "applications/local.codex.TagDesk.desktop"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        "[Desktop Entry]\nType=Application\nName=Tag Desk\n"
        "Comment=Scan RFID labels and assign them to items\n"
        f"Exec={quote(sys.executable)} {quote(app)}\n"
        "Icon=accessories-dictionary\nTerminal=false\nCategories=Utility;\n")
    destination.chmod(0o755)
    print(f"Installed {destination}. Search for Tag Desk in your application launcher.")
