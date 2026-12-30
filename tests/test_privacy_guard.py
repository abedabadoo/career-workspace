import importlib.util
from pathlib import Path


spec = importlib.util.spec_from_file_location(
    "public_guard", Path(__file__).resolve().parents[1] / "tools/check_public_tree.py"
)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def test_public_guard_rejects_profiles_and_private_files():
    for name in ("src/data/candidate.json", "work/account.profile.json", "workspace/local.json",
                 "notes/backup.sqlite3", "output/r.pdf", ".env.local", "secrets/signing.pfx"):
        assert guard.path_findings(name)
    assert not guard.path_findings("src/career_core/profile.py")


def test_public_guard_redacts_findings_and_permits_fictional_examples():
    assert not guard.content_findings("tests/fixture.txt", b"Fictional applicant: sample@example.invalid")
    address = ("someone" + "@" + "mail" + ".com").encode()
    assert guard.content_findings("notes.txt", address) == ["non-example email address"]
    home = ("C:" + "/Users/" + "private-person" + "/file").encode()
    assert "machine-specific home path" in guard.content_findings("notes.txt", home)
    key = ("ghp" + "_" + "x" * 36).encode()
    assert "credential-shaped value" in guard.content_findings("notes.txt", key)
    assert guard.content_findings("image.png", b"\xff\x00") == ["unreviewed binary asset"]


def test_reviewed_fonts_are_hash_pinned():
    for name in guard.REVIEWED_BINARY:
        source = guard.ROOT / name
        assert guard.content_findings(name, source.read_bytes()) == []
        assert guard.content_findings(name, b"unexpected bytes") == ["reviewed binary digest changed"]
