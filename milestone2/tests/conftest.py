import httpx
import pytest

import shard


class FakeNetwork:
    def __init__(self):
        self.apps = {}

    def start_shard(self, shard_id):
        url = f"http://{shard_id}:8000"
        self.apps[url] = shard.create_app(shard_id)
        return url

    def store(self, url):
        return self.apps[url].state.store

    def client_factory(self, url):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.apps[url]))


@pytest.fixture
def net():
    return FakeNetwork()
