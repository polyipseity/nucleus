"""Verify git is executable."""

import shutil
import subprocess


def test_git_executable():
    git_path = shutil.which("git")
    assert git_path is not None
    result = subprocess.run([git_path, "--version"], capture_output=True, check=False)
    assert result.returncode == 0
