import pytest

from ais_shader import dask_utils


class FakeClient:
    dashboard_link = "http://dashboard"

    def __init__(self, address=None):
        self.address = address


@pytest.fixture(autouse=True)
def fake_client(monkeypatch):
    monkeypatch.setattr(dask_utils, "Client", FakeClient)


def test_connects_to_the_given_scheduler():
    assert dask_utils.get_dask_client("tcp://host:1", local_fallback=False).address == "tcp://host:1"


def test_starts_a_local_client_only_with_fallback():
    assert dask_utils.get_dask_client().address is None
    assert dask_utils.get_dask_client(local_fallback=False) is None


def test_rejects_an_unknown_cluster_type():
    with pytest.raises(ValueError, match="cluster_type"):
        dask_utils.get_dask_client(cluster_type="pbs")
