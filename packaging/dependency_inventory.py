"""Emit a native build-environment SPDX inventory and exact dependency versions."""
import argparse
from datetime import datetime, timezone
from importlib import metadata
import json
from pathlib import Path
import re

from career_workspace import VERSION
from career_workspace.hardware import architecture
import platform


def inventory():
    entries = sorted(metadata.distributions(), key=lambda item: item.metadata["Name"].lower())
    packages = []
    for distribution in entries:
        name = distribution.metadata["Name"]
        version = distribution.version
        identifier = "SPDXRef-Package-" + re.sub(r"[^A-Za-z0-9.-]", "-", name)
        packages.append({"name": name, "SPDXID": identifier, "versionInfo": version, "downloadLocation": "NOASSERTION",
                         "filesAnalyzed": False, "licenseConcluded": "NOASSERTION", "licenseDeclared": "NOASSERTION",
                         "copyrightText": "NOASSERTION"})
    system = platform.system().lower()
    arch = architecture(platform.machine())
    namespace = f"https://github.com/abedabadoo/career-workspace/releases/v{VERSION}/{system}-{arch}/build-environment"
    doc = {"spdxVersion": "SPDX-2.3", "dataLicense": "CC0-1.0", "SPDXID": "SPDXRef-DOCUMENT",
           "name": f"Career Workspace {VERSION} {system} {arch} build environment dependency inventory",
           "documentNamespace": namespace, "creationInfo": {"created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "creators": ["Tool: Career Workspace native dependency inventory"]}, "packages": packages,
           "relationships": [{"spdxElementId": "SPDXRef-DOCUMENT", "relationshipType": "DESCRIBES",
                              "relatedSpdxElement": item["SPDXID"]} for item in packages]}
    return doc, [f"{item['name']}=={item['versionInfo']}" for item in packages if item["name"].lower().replace("_", "-") != "career-workspace"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    doc, lock = inventory()
    system = "macos" if platform.system() == "Darwin" else platform.system().lower()
    arch = architecture(platform.machine())
    prefix = f"CareerWorkspace-{VERSION}-{system}-{arch}"
    (args.output / (prefix + "-build-dependencies.spdx.json")).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    (args.output / (prefix + "-build-requirements.txt")).write_text("\n".join(lock) + "\n", encoding="utf-8")
