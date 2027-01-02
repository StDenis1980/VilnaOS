# SPDX-License-Identifier: Apache-2.0
import base64
import hashlib
import http.client
import io
import shutil
import subprocess

import pytest

from vilna_mcp_reference import download, library, text
from vilna_mcp_reference.client import Client, _one_script, _subject
from vilna_mcp_reference.server import Server

PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAADAAAAAwCAIAAADYYG7QAAAAN0lEQVR42u3OMQEAAAgDoK1/aM3g4QcJaCbD"
    "nwxOTk5OTk5OTk5OTk5OTk5OTk5OTk5OTk5OTk5OTk5OTo0FZ0sBX1Sq1bIAAAAASUVORK5CYII="
)
PAGE = '<html><head><meta charset="utf-8"><title>{0}</title></head><body>{1}</body></html>'


def test_only_named_snapshots_are_books_and_the_newest_wins(tmp_path):
    for name in (
        "wikipedia_uk_top_mini_2026-07.zim",
        "wikipedia_uk_top_mini_2026-10.zim",
        "wiktionary_en_simple_all_nopic_2026-10.zim",
        "notes.zim",
        "wikipedia_uk_top_mini_2026-11.zim.part",
    ):
        (tmp_path / name).write_bytes(b"x")
    found = library.books(tmp_path)
    assert [(b.project, b.lang, b.snapshot) for b in found] == [
        ("wiktionary", "en_simple", "10.2026"),
        ("wikipedia", "uk", "10.2026"),
    ]
    assert found[0].host == "simple.wiktionary.org"


def test_text_leaves_out_scripts_and_footnotes():
    html = "<p>Київ<sup>[1]</sup> — столиця.</p><script>evil()</script><style>p{}</style>"
    assert text.plain(html, 100) == "Київ — столиця."
    boxed = "<table><tr><td>Країна</td></tr></table><p>Київ — столиця.</p>"
    assert text.plain(boxed, 100) == "Київ — столиця.\nКраїна"
    footer = "<p>Дім.</p><div>Приховані категорії:</div><p>службове</p>"
    assert text.plain(footer, 100) == "Дім."
    assert text.plain("<p>↑ Київ {{cite web}} Шаблон:Місто</p>", 100) == "Київ"
    assert text.plain("<p>" + "слово " * 100 + "</p>", 20).endswith("…")


def test_nothing_downloaded_is_said_not_invented(tmp_path):
    out = Client(tmp_path).reference_search("Київ")
    assert out["available"] is False and out["reason"] == "nothing_downloaded"
    assert out["articles"] == []


def test_a_follow_on_question_asks_for_its_subject():
    assert _subject("а хто така Леся Українка?") == "Леся Українка"
    assert _subject("And what is a quasar?") == "quasar"
    assert _subject("А. П. Чехов") == "А. П. Чехов"


class _Index:
    """A reader whose full-text index also returns a stranger to the question."""

    def __init__(self, books):
        self.paths = tuple(b.path for b in books)
        self.process = self

    def poll(self):
        return None

    def article(self, book, path):
        return "<p>Канберра — столиця Австралії.</p>" if path == "Канберра" else None

    def search(self, book, query, limit):
        return [("Smart", "Smart")] if "кмітлив" in query else []

    def suggest(self, book, term):
        return [("Українка Леся", "Леся")] if term == "Українка" else []

    def close(self):
        pass


class _Stranger(_Index):
    def search(self, book, query, limit):
        return [("Вавилов", "Vavilov")]  # whatever was asked

    def article(self, book, path):
        return "<p>Вавилов — генетик.</p>" if path == "Vavilov" else super().article(book, path)


def test_strangers_are_left_out_and_a_named_article_is_found(tmp_path):
    (tmp_path / NAME).write_bytes(b"x")
    client = Client(tmp_path, start=_Stranger)
    # Alone, a stranger is still better than "nothing found"; next to a named article not.
    assert [a["title"] for a in client.reference_search("photosynthesis")["articles"]] == [
        "Вавилов"
    ]
    found = client.reference_search("докладніше про Канберру")["articles"]
    assert [a["title"] for a in found] == ["Канберра"]
    assert client.reference_search("а докладніше?")["reason"] == "no_subject"


def test_a_meaning_is_not_taken_from_an_article_that_only_uses_the_word(tmp_path):
    (tmp_path / NAME).write_bytes(b"x")
    client = Client(tmp_path, start=_Index)
    found = client.reference_search("що означає слово Канберра?")["articles"]
    assert [a["title"] for a in found] == ["Канберра"]


class _Long(_Index):
    def article(self, book, path):
        return f"<p>початок {'слово ' * 150}кінець</p>" if path in ("Київ", "Леся") else None


def test_more_gives_what_follows_and_a_mistyped_name_is_found(tmp_path):
    (tmp_path / NAME).write_bytes(b"x")
    client = Client(tmp_path, start=_Long)
    first = client.reference_search("Київ")["articles"][0]["text"]
    rest = client.reference_search("Київ", more=True)["articles"][0]["text"]
    assert "кінець" not in first and rest.endswith("кінець") and "початок" not in rest
    found = client.reference_search("Леса Українка")["articles"]
    assert [a["title"] for a in found] == ["Українка Леся"]


def test_latin_parts_of_a_compound_stay_latin():
    assert _one_script("PDF-файл") == "PDF-файл"
    assert _one_script("фотosинтез") == "фотосинтез"


def test_server_refuses_unknown_arguments(tmp_path):
    answer = Server(Client(tmp_path)).call("reference_search", {"query": "a", "url": "x"})
    assert answer["isError"] is True


needs_kiwix = pytest.mark.skipif(
    not (shutil.which("kiwix-serve") and shutil.which("zimwriterfs")),
    reason="needs kiwix-tools and zim-tools",
)


@needs_kiwix
def test_search_a_real_file(tmp_path):
    src, folder = tmp_path / "src", tmp_path / "books"
    src.mkdir()
    folder.mkdir()
    (src / "i.png").write_bytes(base64.b64decode(PNG))
    (src / "index.html").write_text(PAGE.format("Main", "main"), "utf-8")
    body = "<h1>Київ</h1><p>Київ — столиця України, місто на річці Дніпро.</p>"
    (src / "Київ").write_text(PAGE.format("Київ", body), "utf-8")
    body = "<h1>Дніпро</h1><p>Дніпро — річка, на якій стоїть місто Київ.</p>"
    (src / "Дніпро.html").write_text(PAGE.format("Дніпро", body), "utf-8")
    subprocess.run(
        ["zimwriterfs", "-w", "index.html", "-I", "i.png", "-l", "ukr", "-t", "test"]
        + ["-d", "test", "-L", "test reference", "-c", "me", "-p", "me", "-n", "w"]
        + [str(src), str(folder / "wikipedia_uk_top_mini_2026-10.zim")],
        check=True,
        capture_output=True,
    )
    client = Client(folder)
    try:
        out = client.reference_search("київ", lang="uk_UA.UTF-8")
        found = client.reference_search("що таке річка?", limit=1)
    finally:
        client.close()
    first = out["articles"][0]
    assert first["title"] == "Київ" and "столиця України" in first["text"]
    assert first["licence"] == "CC BY-SA 4.0" and first["snapshot"] == "10.2026"
    assert first["url"].startswith("https://uk.wikipedia.org/wiki/")
    assert [a["title"] for a in found["articles"]] == ["Дніпро"]  # full-text search


DATA = b"zim bytes"
NAME = "wikipedia_uk_top_mini_2026-10.zim"


def _kiwix(sha=None, data=DATA, host="lb.download.kiwix.org"):
    href = f"https://{host}/zim/wikipedia/{NAME}"
    feed = (
        '<feed xmlns="http://www.w3.org/2005/Atom"><entry><flavour>mini</flavour>'
        f'<link rel="{download.ACQUISITION}" href="{href}"/></entry></feed>'
    )
    meta = (
        f'<metalink xmlns="urn:ietf:params:xml:ns:metalink"><file name="{NAME}">'
        f'<size>{len(DATA)}</size><hash type="sha-256">{sha or hashlib.sha256(DATA).hexdigest()}'
        "</hash></file></metalink>"
    )
    seen = []

    def opener(url):
        seen.append(url)
        if url.startswith(download.CATALOG):
            body = feed if "wikipedia_uk_top" in url else '<feed xmlns="x"/>'
            return io.BytesIO(body.encode())
        return io.BytesIO(meta.encode() if url.endswith(".meta4") else data)

    return opener, seen


def test_download_only_after_yes(tmp_path):
    opener, seen = _kiwix()
    said = []
    assert download.get("uk", tmp_path, lambda _: "", said.append, opener) == 1
    assert not list(tmp_path.iterdir())
    assert not any(url.endswith(".zim") for url in seen)
    assert any("10.2026" in line for line in said)

    old = tmp_path / "wikipedia_uk_top_mini_2026-07.zim"
    old.write_bytes(b"old")
    (tmp_path / "wikipedia_uk_top_mini_2026-08.zim.part").write_bytes(b"half")
    own = tmp_path / "wikipedia_uk_all_maxi_2026-04.zim"
    own.write_bytes(b"put here by hand")
    assert download.get("uk", tmp_path, lambda _: "так", said.append, opener) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([own.name, NAME])


@pytest.mark.parametrize("kwargs", [{"sha": "0" * 64}, {"data": DATA + b"more"}])
def test_a_damaged_file_is_not_kept(tmp_path, kwargs):
    opener, _ = _kiwix(**kwargs)
    old = tmp_path / "wikipedia_uk_top_mini_2026-07.zim"
    old.write_bytes(b"old")
    with pytest.raises(download.DownloadError):
        download.get("uk", tmp_path, lambda _: "y", lambda _: None, opener)
    assert [p.name for p in tmp_path.iterdir()] == [old.name]


def test_another_host_in_the_catalog_is_not_used():
    opener, _ = _kiwix(host="evil.example")
    assert download.find("wikipedia_uk_top", "mini", opener) is None


def test_english_asks_for_the_simple_wiktionary():
    assert download.wanted("en")[1] == ("wiktionary_en-simple_all", "nopic")
    book = library.parse(library.Path("wiktionary_en-simple_all_nopic_2026-10.zim"))
    assert book is not None and book.host == "simple.wiktionary.org"


class _Answer(io.BytesIO):
    def __init__(self, data, status):
        super().__init__(data)
        self.status = status


def test_a_broken_download_goes_on_where_it_stopped(tmp_path):
    opener, _ = _kiwix()
    remote = download.find("wikipedia_uk_top", "mini", opener)
    starts = []

    def broken(url, start=0):
        starts.append(start)
        if len(starts) == 1:
            raise http.client.IncompleteRead(b"")
        return _Answer(DATA[start : start + 4], 206 if start else 200)

    assert download.fetch(remote, tmp_path, broken).read_bytes() == DATA
    assert starts == [0, 0, 4, 8]


def test_an_english_question_gets_nothing_from_a_ukrainian_set(tmp_path):
    (tmp_path / "wikipedia_uk_top_mini_2026-10.zim").write_bytes(b"x")
    client = Client(tmp_path, start=lambda books: pytest.fail("not searched"))
    out = client.reference_search("photosynthesis", lang="en")
    assert out["reason"] == "no_language" and out["articles"] == []
