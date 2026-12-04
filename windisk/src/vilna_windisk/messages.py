# SPDX-License-Identifier: GPL-3.0-or-later
"""What Vilna tells the person about a cloud folder on a Windows disk."""

from __future__ import annotations

from dataclasses import dataclass

from .i18n import _
from .scan import Report

# The notification's picture (vilna-icon-theme): a disk that cannot be read, or the
# empty-cloud emblem that Files also puts on a folder with files only in the cloud.
ICON_UNREADABLE = "drive-harddisk-symbolic"
ICON_CLOUD_ONLY = "emblem-vilna-cloud-only-symbolic"
EMBLEM_CLOUD_ONLY = "vilna-cloud-only"


@dataclass(frozen=True)
class Message:
    title: str
    body: str
    icon: str = ICON_UNREADABLE


def message(report: Report) -> Message | None:
    """One notification for one cloud folder, or None when all its files are here."""
    name = report.folder.name
    if report.unreadable or report.unreadable_inside:
        # ntfs-3g: the folder (or one inside it) is a link that cannot be followed.
        return Message(
            _("The folder {folder} from the Windows disk cannot be opened").format(folder=name),
            _(
                "Windows keeps it with “Files On-Demand” of a cloud app, and the NTFS "
                "driver in use cannot read such folders. Unmount the Windows disk in Files and "
                "open it again. If it still does not open, copy the files into an ordinary "
                "folder in Windows."
            ),
        )
    if report.cloud_only:
        count = str(report.cloud_only) if report.complete else f"{report.cloud_only}+"
        return Message(
            _("Some files in {folder} are only in the cloud").format(folder=name),
            _(
                "Files from the Windows disk that are not stored on it: {count}. They cannot "
                "be opened here. To have them in Vilna: in Windows, right-click the folder, "
                "choose “Always keep on this device”, wait until the files are "
                "downloaded and shut Windows down fully (not sleep or hibernation)."
            ).format(count=count),
            ICON_CLOUD_ONLY,
        )
    return None
