# SPDX-License-Identifier: GPL-3.0-or-later
"""The request the side panel writes for a chosen file is one Gloxi reads itself (#1113).

The words live in the Shell extension, the reading in gloxi: this keeps the
two in step, in every language of the panel.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from gloxi import file_read

ROOT = Path(__file__).resolve().parents[2]
PANEL = ROOT / "shell-extension/vilna@stdenis1980.github.io/lib/gloxiPanel.js"
PATHS = ["/home/a/Documents/My bill.pdf", "/home/a/Documents/list.txt"]


# The package build has neither node nor the extension beside gloxi.
@pytest.mark.skipif(shutil.which("node") is None or not PANEL.exists(), reason="needs node")
def test_gloxi_reads_the_file_the_panel_asks_about() -> None:
    script = (
        f"import {{LANGUAGES, fileWords, panelText}} from {json.dumps(PANEL.as_uri())};"
        f"const paths = {json.dumps(PATHS)};"
        "console.log(JSON.stringify(LANGUAGES.map(c => [c,"
        " fileWords(panelText([c]), paths.slice(0, 1), true),"
        " fileWords(panelText([c]), paths, true)])));"
    )
    done = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    for code, one, two in json.loads(done.stdout):
        assert file_read.wanted(one) == (PATHS[0],), (code, one)
        assert file_read.wanted(two) == tuple(PATHS), (code, two)
