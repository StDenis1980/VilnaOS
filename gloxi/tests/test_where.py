# SPDX-License-Identifier: GPL-3.0-or-later
"""The indicator of where an answer is thought: local, masked, cloud."""

from fake_server import FakeLlamaServer
from helpers import make_router

from gloxi import where
from gloxi.config import ModelEndpoint, RouterPolicy
from gloxi.llm import ChatClient
from gloxi.router import Router


class Guard:
    def mask_messages(self, messages):
        return list(messages)

    def unmask_stream(self, chunks):
        yield from chunks


def _routes(guard):
    router = make_router(
        FakeLlamaServer(),
        FakeLlamaServer(),
        RouterPolicy(cloud_allowed=True),
        guard_factory=(lambda: Guard()) if guard else None,
    )
    return router, router.decide("a", force="local"), router.decide("a", force="cloud")


def test_three_places_with_three_different_captions():
    router, local, cloud = _routes(guard=True)
    router_open, _, cloud_open = _routes(guard=False)
    places = [
        where.place(local, router.masks_cloud),
        where.place(cloud, router.masks_cloud),
        where.place(cloud_open, router_open.masks_cloud),
    ]
    assert places == ["local", "masked", "cloud"]
    captions = {
        where.label(local, router.masks_cloud),
        where.label(cloud, router.masks_cloud),
        where.label(cloud_open, router_open.masks_cloud),
    }
    assert len(captions) == 3
    assert "not masked" in where.label(cloud_open, False)


def test_a_local_model_on_another_computer_is_not_called_this_computer():
    other = ModelEndpoint(url="http://192.168.1.20:8080/v1", model="local")
    router = Router(
        ChatClient(other, transport=FakeLlamaServer().transport()), None, RouterPolicy()
    )
    route = router.decide("a")
    assert where.place(route, False) == "local"
    label = where.label(route, False)
    assert "192.168.1.20" in label
    assert label != where.label(make_router(FakeLlamaServer()).decide("a"), False)
