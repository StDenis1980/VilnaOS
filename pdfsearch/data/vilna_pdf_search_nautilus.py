# SPDX-License-Identifier: GPL-3.0-or-later
"""«Make a searchable PDF» in the menu of Files, for PDFs and pictures (#1122)."""

import subprocess

from gi.repository import GObject, Nautilus

from vilna_pdf_search.i18n import _

TYPES = ("application/pdf", "image/jpeg", "image/png", "image/tiff")


class VilnaPdfSearch(GObject.GObject, Nautilus.MenuProvider):
    def get_file_items(self, files):
        if not files or any(
            f.get_uri_scheme() != "file" or f.get_mime_type() not in TYPES for f in files
        ):
            return []
        paths = [f.get_location().get_path() for f in files]
        item = Nautilus.MenuItem(name="VilnaPdfSearch::make", label=_("Make a searchable PDF"))
        item.connect("activate", self._open, paths)
        return [item]

    def _open(self, _item, paths):
        subprocess.Popen(["vilna-pdf-search-gui", *paths], start_new_session=True)
