"""Use an independent file tree to check losses that database counts cannot reveal."""

import json
import os
from pathlib import Path
import shutil
import stat
import sys

import pytest

from scripts import verify_installation_files as files


def test_preserve_every_resource_and_detect_restore_drift(tmp_path, monkeypatch):
    live = tmp_path / "source"
    backup = tmp_path / "copy"
    manifest = tmp_path / "manifest.json"
    (live / "empty").mkdir(parents=True)
    (live / "logs").mkdir()
    (live / "logs" / "a\nb").write_bytes(b"old")
    (live / "paper one.pdf").write_bytes(b"paper")
    (live / "lens.sqlite").write_bytes(b"archive")
    shutil.copytree(live, backup)

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["verify", *map(str, args)])
        return files.main()

    assert invoke(live, "--report", manifest) == 0
    assert stat.S_IMODE(manifest.stat().st_mode) == 0o600
    original = manifest.read_bytes()
    assert invoke(live, "--report", manifest) == 2
    assert manifest.read_bytes() == original
    ok = tmp_path / "ok.json"
    assert invoke(backup, "--compare", manifest, "--report", ok) == 0
    assert not any(json.loads(ok.read_text()).values())
    (backup / "logs" / "a\nb").write_bytes(b"new")
    (backup / "empty").rmdir()
    (backup / "lens.sqlite").rename(backup / "renamed")
    pdf = backup / "paper one.pdf"
    pdf.chmod(pdf.stat().st_mode ^ stat.S_IXUSR)
    diff = tmp_path / "diff.json"
    assert invoke(backup, "--compare", manifest, "--report", diff) == 2
    assert json.loads(diff.read_text()) == {
        "missing": ["empty", "lens.sqlite"],
        "extra": ["renamed"],
        "changed": ["logs/a\nb", "paper one.pdf"],
    }
    with pytest.raises(SystemExit):
        invoke(live, "--report", live / "nested.json")
    assert not (live / "nested.json").exists()


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo"])
def test_special_files_stop_the_manifest(tmp_path, kind):
    outside = tmp_path / "outside"
    outside.write_bytes(b"outside")
    tree = tmp_path / "tree"
    tree.mkdir()
    target = tree / "entry"
    if kind == "symlink":
        target.symlink_to(outside)
    elif kind == "hardlink":
        target.hardlink_to(outside)
    else:
        os.mkfifo(target)
    with pytest.raises(ValueError):
        files.inventory(tree)


def test_file_mutation_during_inspection_fails(tmp_path, monkeypatch):
    (tmp_path / "paper").write_bytes(b"source")
    digest = files.file_digest

    def change(stream, algorithm):
        value = digest(stream, algorithm)
        (tmp_path / "paper").write_bytes(b"updated")
        return value

    monkeypatch.setattr(files, "file_digest", change)
    with pytest.raises(ValueError, match="changed"):
        files.inventory(Path(tmp_path))
