"""Reject unreviewed application-license obligations from Trivy's JSON inventory."""

import json
from pathlib import Path
import sys


def main():
    data = json.loads(Path(sys.argv[1]).read_text())
    reviewed_xz_package = any(
        pkg.get("ID") == "liblzma5@5.8.1-1+deb13u2"
        and pkg.get("SrcName") == "xz-utils"
        and pkg.get("Repository", {}).get("Class") == "official"
        for result in data.get("Results", [])
        if result.get("Class") == "os-pkgs" and result.get("Type") == "debian"
        for pkg in result.get("Packages", [])
    )
    licenses = [
        entry
        for result in data.get("Results", [])
        for entry in result.get("Licenses", [])
    ]
    if not licenses:
        raise SystemExit(
            "No license inventory returned; cannot claim license verification"
        )
    blocked = [
        entry
        for result in data.get("Results", [])
        for entry in result.get("Licenses", [])
        if (
            "AGPL" in entry.get("Name", "").upper()
            or entry.get("Name", "").lower() in {"unknown", "unlicensed", "none"}
        )
        # Debian's copyright assigns "none" to po/LINGUAS, a list of language codes.
        # https://packages.debian.org/trixie/liblzma5
        and not (
            reviewed_xz_package
            and result.get("Target") == "OS Packages"
            and entry.get("PkgName") == "liblzma5"
            and entry.get("Name") == "none"
            and entry.get("FilePath") == ""
        )
    ]
    if blocked:
        names = sorted({entry.get("PkgName", "unknown package") for entry in blocked})
        raise SystemExit(
            "Owner/legal review required; no blanket exception: " + ", ".join(names)
        )
    if reviewed_xz_package:
        print("Checked Debian liblzma5 metadata for the po/LINGUAS entry.")
    print(
        f"PASS: {len(licenses)} license records; not a substitute for media/model provenance review"
    )


if __name__ == "__main__":
    main()
