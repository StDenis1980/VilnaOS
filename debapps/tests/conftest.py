# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
# The tests read English: the person's language must not change them.
os.environ["LANGUAGE"] = "C"
