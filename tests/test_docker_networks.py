from app.services import docker_service


class _FakeNetwork:
    id = "net1234567890"
    short_id = "net1234567890"[:12]
    name = "demo_net"

    def __init__(self):
        self.attrs = {
            "Driver": "bridge",
            "Scope": "local",
            "Internal": False,
            "Attachable": False,
            "Labels": {},
        }
        self.reload_called = False

    def reload(self):
        self.reload_called = True
        self.attrs = {
            **self.attrs,
            "Containers": {
                "abc123": {
                    "Name": "demo-web-1",
                    "IPv4Address": "172.18.0.2/16",
                }
            },
        }


class _FakeNetworks:
    def __init__(self, rows):
        self._rows = rows

    def list(self):
        return self._rows


class _FakeClient:
    def __init__(self, rows):
        self.networks = _FakeNetworks(rows)


def test_list_networks_reloads_network_detail_before_counting_containers(monkeypatch):
    network = _FakeNetwork()
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: _FakeClient([network]))

    rows = docker_service.list_networks()

    assert network.reload_called is True
    assert rows[0]["containers"] == 1
    assert rows[0]["container_rows"] == [
        {
            "id": "abc123",
            "name": "demo-web-1",
            "ipv4_address": "172.18.0.2/16",
        }
    ]
    assert rows[0]["removable"] is False
