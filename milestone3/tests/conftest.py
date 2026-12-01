import httpx
import pytest

import shard


class FakeNetwork:
    def __init__(self):
        self.apps = {}

    def start_shard(self, shard_id, replica_id=None):
        replica_id = replica_id or shard_id
        url = f"http://{replica_id}:8000"
        self.apps[url] = shard.create_app(shard_id, replica_id)
        return url

    def store(self, url):
        return self.apps[url].state.store

    def client_factory(self, url):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.apps[url]))


@pytest.fixture
def net():
    return FakeNetwork()
