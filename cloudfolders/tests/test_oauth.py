# SPDX-License-Identifier: GPL-3.0-or-later
"""One sign-in through the Tinta Drive application: the browser and Microsoft stand-ins."""

import contextlib
import json
import stat
import threading
import urllib.parse
import urllib.request

import pytest

from vilna_cloudfolders import oauth, plan
from vilna_cloudfolders.settings import Account

APP = "11111111-2222-3333-4444-555555555555"


def browser(extra: str = "", query: dict | None = None):
    """Stands in for the person's browser: follows the link back to the loopback page."""
    seen = []

    def open_link(url):
        seen.append(url)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        back = q["redirect_uri"][0]
        answer = query or {"code": "C0DE", "state": q["state"][0]}

        def go():
            if extra:  # a request that is not ours comes first
                with contextlib.suppress(OSError):
                    urllib.request.urlopen(f"{back}/{extra}", timeout=5).read()
            urllib.request.urlopen(f"{back}/?{urllib.parse.urlencode(answer)}", timeout=5).read()

        threading.Thread(target=go, daemon=True).start()

    return open_link, seen


class Microsoft:
    """Stands in for the token endpoint and Microsoft Graph."""

    def __init__(self):
        self.forms = []
        self.n = 0

    def post(self, url, form):
        self.forms.append(form)
        self.n += 1
        return {"access_token": f"AT{self.n}", "refresh_token": f"RT{self.n}", "expires_in": 3600}

    def get(self, url, token):
        assert token == "AT1"
        return {"id": "drive-123", "driveType": "personal"}


@pytest.fixture
def account(home):
    return Account(id="onedrive", app_id=APP)


def test_one_sign_in_gives_each_program_its_own_token(account):
    ms = Microsoft()
    open_link, seen = browser(extra="favicon.ico")
    oauth.sign_in(account, APP, open_link, post=ms.post, get=ms.get, wait=10)

    query = urllib.parse.parse_qs(urllib.parse.urlsplit(seen[0]).query)
    assert query["client_id"] == [APP] and query["code_challenge_method"] == ["S256"]
    first, second = ms.forms
    assert first["code"] == "C0DE" and first["redirect_uri"] == query["redirect_uri"][0]
    assert second["grant_type"] == "refresh_token"

    conf = plan.rclone_config_path(account)
    text = conf.read_text()
    assert "client_id = " + APP in text and "drive_id = drive-123" in text
    token = json.loads(text.split("token = ", 1)[1].splitlines()[0])
    onedrive = (account.confdir() / "refresh_token").read_text()
    assert token["refresh_token"] != onedrive  # separate tokens, not one shared
    for path in (conf, account.confdir() / "refresh_token"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_other_accounts_in_rclone_conf_stay(account):
    conf = plan.rclone_config_path(account)
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text("[work]\ntype = onedrive\ntoken = keep\n\n[onedrive]\ntoken = old\n")
    oauth.write_rclone(account, APP, '{"refresh_token":"new"}', {"id": "d"})
    text = conf.read_text()
    assert "token = keep" in text and "token = old" not in text


def test_a_refused_sign_in_writes_nothing(account):
    ms = Microsoft()
    open_link, _ = browser()

    def refuse(url):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        browser(query={"error": "access_denied", "state": q["state"][0]})[0](url)

    with pytest.raises(oauth.OAuthError, match="did not finish"):
        oauth.sign_in(account, APP, refuse, post=ms.post, get=ms.get, wait=10)
    assert not ms.forms
    assert not (account.confdir() / "refresh_token").exists()


def test_without_an_application_id_there_is_no_one_step_sign_in(account, monkeypatch):
    monkeypatch.delenv("VILNA_CLOUD_APP_ID", raising=False)
    monkeypatch.setattr(oauth, "VILNA_APP_ID", "")
    assert oauth.app_id() == ""
    monkeypatch.setenv("VILNA_CLOUD_APP_ID", "not-an-id")
    assert oauth.app_id() == ""
    monkeypatch.setenv("VILNA_CLOUD_APP_ID", APP)
    assert oauth.app_id() == APP


def test_onedrive_uses_the_application_the_token_belongs_to(account):
    assert APP in plan.onedrive_config(account)
    assert "application_id" not in plan.onedrive_config(Account(id="onedrive"))
