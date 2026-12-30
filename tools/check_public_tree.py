"""Reject private-data-shaped content from the tracked public source tree.

This guard reports file paths and finding categories, never matched values.
It supplements the maintainer's local private-data audit.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path, PurePosixPath
import re
import subprocess


ROOT = Path(__file__).resolve().parents[1]
FONT_ROOT = "src/resume_engine/fonts/"
REVIEWED_BINARY = {
    FONT_ROOT + "LiberationSans-Bold.ttf": "788abee4c806d660e8aee46689dd8540cd4bb98da03dcc9d171ce3efd99a9173",
    FONT_ROOT + "LiberationSans-BoldItalic.ttf": "698da70fc191cc5f33ad4d6d3fe830fe4624b898ea2e3169955928b7c491f1ee",
    FONT_ROOT + "LiberationSans-Italic.ttf": "e5bae5c4cde31f22142753855f4f8fb86da6ff39955ed3c0a11248b0d16948b0",
    FONT_ROOT + "LiberationSans-Regular.ttf": "76d04c18ea243f426b7de1f3ad208e927008f961dc5945e5aad352d0dfde8ee8",
}
PRIVATE_SUFFIX = {
    ".pdf", ".docx", ".doc", ".sqlite", ".sqlite3", ".db", ".log", ".zip",
    ".gguf", ".safetensors", ".pem", ".key", ".pfx", ".p12", ".exe", ".dmg",
}
PRIVATE_FOLDERS = {".local-runs", "workspace", "downloads", "documents", "personal", ".venv"}
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<!\d)(?:\+1[ -]?)?(?:\(\d{3}\)|\d{3})[ .-]\d{3}[ .-]\d{4}(?!\d)")
HOME_PATH = re.compile(r"(?i)(?:[A-Z]:[\\/]+Users[\\/]+[^\\/\s\"']+|/(?:Users|home)/[^/\s\"']+)")
SECRET = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{35,}"
    r"|AKIA[A-Z0-9]{16}|ASIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{15,})\b"
    r"|-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"
)


def path_findings(name: str) -> list[str]:
    path = PurePosixPath(name.lower())
    if name in REVIEWED_BINARY:
        return []
    if (path.suffix in PRIVATE_SUFFIX or path.name.startswith(".env")
            or path.name.endswith((".profile.json", ".sqlite3-wal", ".sqlite3-shm"))
            or path.name in {"candidate.json", "profile.json", "workspace.json"}
            or PRIVATE_FOLDERS.intersection(path.parts)):
        return ["private-data artifact or runtime directory"]
    return []


def content_findings(name: str, data: bytes) -> list[str]:
    findings = path_findings(name)
    if name in REVIEWED_BINARY:
        if hashlib.sha256(data).hexdigest() != REVIEWED_BINARY[name]:
            findings.append("reviewed binary digest changed")
        return findings
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return findings + ["unreviewed binary asset"]
    if SECRET.search(text):
        findings.append("credential-shaped value")
    if HOME_PATH.search(text):
        findings.append("machine-specific home path")
    for address in EMAIL.findall(text):
        domain = address.rsplit("@", 1)[1].lower()
        if not (domain.endswith((".invalid", ".test", ".example", ".localhost"))
                or domain in {"example.com", "example.org", "example.net", "users.noreply.github.com"}):
            findings.append("non-example email address")
            break
    for number in PHONE.findall(text):
        digits = re.sub(r"\D", "", number)[-10:]
        if not (digits[3:6] == "555" and digits[6:8] == "01"):
            findings.append("non-example phone number")
            break
    return findings


def git(*arguments: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *arguments], check=True, capture_output=True).stdout


def check(history: bool) -> int:
    findings = []
    tracked = git("ls-files", "--stage", "-z").decode("utf-8").split("\x00")
    for entry in filter(None, tracked):
        metadata, path = entry.split("\t", 1)
        mode, oid, stage = metadata.split()
        if mode == "120000" or stage != "0":
            findings.append((path, "unreviewed link or unstaged conflict"))
            continue
        for finding in content_findings(path, git("cat-file", "blob", oid)):
            findings.append((path, finding))
    if history:
        for line in git("rev-list", "--objects", "--all").decode("utf-8", errors="replace").splitlines():
            oid, separator, path = line.partition(" ")
            if not separator or git("cat-file", "-t", oid).strip() != b"blob":
                continue
            for finding in content_findings(path, git("cat-file", "blob", oid)):
                findings.append((f"history:{path}", finding))
    for path, finding in sorted(set(findings)):
        print(f"{path}: {finding}")
    if findings:
        return 1
    print(f"Public source privacy check passed for {len(tracked) - 1} tracked entries" +
          (" and committed history." if history else "."))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--history", action="store_true")
    raise SystemExit(check(parser.parse_args().history))
