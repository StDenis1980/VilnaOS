# SPDX-License-Identifier: GPL-3.0-or-later
"""The part that reads the documents; runs confined (see confine.py).

``python -m vilna_pdf_search.worker OUT TESS_LANGS INPUT...``: the inputs are
one PDF, or pictures that become the pages of one PDF, in order. Writes OUT and
prints one JSON line on stdout: ``{"ok": true, "pages": n, "blank": m}`` or
``{"ok": false, "error": code}``.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys

# OCRmyPDF exit codes (ocrmypdf.exceptions.ExitCode).
_EXIT = {3: "missing", 7: "failed", 8: "encrypted", 9: "failed"}
# Markers of JPEG segments that carry metadata: APP1 (Exif with the place the
# photo was taken, XMP), APP13 (IPTC), comments.
_METADATA = {0xE1, 0xED, 0xFE}


class Problem(Exception):
    pass


def strip_jpeg(data: bytes) -> bytes:
    """The same JPEG without its metadata segments; the picture is not re-encoded."""
    if data[:2] != b"\xff\xd8":
        return data
    out, at = bytearray(data[:2]), 2
    while at + 4 <= len(data) and data[at] == 0xFF and data[at + 1] != 0xDA:
        end = at + 2 + int.from_bytes(data[at + 2 : at + 4], "big")
        if data[at + 1] not in _METADATA:
            out += data[at:end]
        at = end
    return bytes(out + data[at:])


def first_picture(data: bytes, size: int) -> bytes:
    """The first JPEG of an MPO (HDR and portrait photos of phones), with its Exif.

    The index of the other pictures (APP2 "MPF") goes too, or the file would still
    be read as several pictures. Other APP2 segments (the colour profile) stay.
    """
    data = data[:size]
    out, at = bytearray(data[:2]), 2
    while at + 4 <= len(data) and data[at] == 0xFF and data[at + 1] != 0xDA:
        end = at + 2 + int.from_bytes(data[at + 2 : at + 4], "big")
        if not (data[at + 1] == 0xE2 and data[at + 4 : at + 8] == b"MPF\0"):
            out += data[at:end]
        at = end
    return bytes(out + data[at:])


def _flat(path: str) -> list[bytes]:
    """The pictures of one file as img2pdf takes them: no transparency, no metadata."""
    from PIL import Image

    with Image.open(path) as image:
        if image.format == "MPO":
            # The other frames are a gain map or a second exposure, not more pages.
            with open(path, "rb") as handle:
                return [first_picture(handle.read(), image.mpinfo[0xB002][0]["Size"])]
        if image.format == "JPEG":
            # Orientation is read by img2pdf from the Exif, so keep the bytes here
            # and strip the streams inside the PDF afterwards.
            with open(path, "rb") as handle:
                return [handle.read()]
        frames = []
        for number in range(getattr(image, "n_frames", 1)):
            image.seek(number)
            page = image.convert("RGBA")
            white = Image.new("RGBA", page.size, "white")
            white.alpha_composite(page)
            colour = "L" if image.mode in ("1", "L", "LA") else "RGB"
            buffer = io.BytesIO()
            white.convert(colour).save(buffer, "PNG", dpi=image.info.get("dpi", (300, 300)))
            frames.append(buffer.getvalue())
        return frames


def pictures_to_pdf(paths: list[str], out: str) -> None:
    import img2pdf
    import pikepdf

    try:
        pages = [page for path in paths for page in _flat(path)]
        a4 = (img2pdf.mm_to_pt(210), img2pdf.mm_to_pt(297))
        layout = img2pdf.get_layout_fun(pagesize=a4, auto_orient=True)
        raw = img2pdf.convert(pages, layout_fun=layout, rotation=img2pdf.Rotation.ifvalid)
    except Exception as error:  # a broken or hostile picture
        raise Problem("input") from error
    with pikepdf.open(io.BytesIO(raw)) as pdf:
        for obj in pdf.objects:
            if isinstance(obj, pikepdf.Stream) and obj.get("/Filter") == "/DCTDecode":
                obj.write(strip_jpeg(obj.read_raw_bytes()), filter=pikepdf.Name.DCTDecode)
        pdf.save(out)


def recognise(source: str, out: str, langs: str) -> None:
    jobs = str(min(2, os.cpu_count() or 1))  # 8 GB computers
    command = [sys.executable, "-m", "ocrmypdf", "--skip-text", "--rotate-pages", "--deskew"]
    command += ["--output-type", "pdf", "--jobs", jobs, "-l", langs, source, out]
    done = subprocess.run(command, capture_output=True, text=True, errors="replace")
    if done.returncode == 0:
        return
    sys.stderr.write(done.stderr[-4000:])
    if "DigitalSignatureError" in done.stderr or "digital signature" in done.stderr:
        raise Problem("signed")
    if done.returncode == 2:
        raise Problem("input")
    raise Problem(_EXIT.get(done.returncode, "failed"))


def text_pages(pdf: str) -> tuple[int, int]:
    """(pages, pages with no text at all), so that an empty result is not called a success."""
    from pdfminer.high_level import extract_text

    pages = extract_text(pdf).split("\f")[:-1] or [""]
    return len(pages), sum(not any(c.isalnum() for c in page) for page in pages)


def run(out: str, langs: str, inputs: list[str]) -> dict:
    source = inputs[0]
    if not source.lower().endswith(".pdf"):
        source = os.path.join(os.path.dirname(out), "pictures.pdf")
        pictures_to_pdf(inputs, source)
    recognise(source, out, langs)
    pages, blank = text_pages(out)
    return {"ok": True, "pages": pages, "blank": blank}


def main(argv: list[str]) -> None:
    try:
        answer = run(argv[0], argv[1], argv[2:])
    except Problem as problem:
        answer = {"ok": False, "error": str(problem)}
    except FileNotFoundError:
        answer = {"ok": False, "error": "missing"}
    print(json.dumps(answer))


if __name__ == "__main__":
    main(sys.argv[1:])
