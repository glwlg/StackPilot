import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scripts.gateway import atrust_bypass


def test_rejects_untrusted_interface_and_container_addresses():
    identity = atrust_bypass.Identity("172.17.0.4", "02:42:ac:11:00:04")
    with pytest.raises(ValueError):
        atrust_bypass.nft_batch([identity], 'docker0"; flush ruleset;', False)
    with pytest.raises(ValueError):
        atrust_bypass.nft_batch([atrust_bypass.Identity("172.17.0.4; flush ruleset", identity.mac)], "docker0", False)
    with pytest.raises(ValueError):
        atrust_bypass.nft_batch([atrust_bypass.Identity(identity.address, "invalid-mac")], "docker0", False)


def test_never_replaces_an_unrelated_policy_rule(monkeypatch):
    calls = []

    def command(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout=json.dumps([{"priority": 8990, "table": "other"}]))

    monkeypatch.setattr(atrust_bypass, "command", command)
    with pytest.raises(RuntimeError, match="已被占用"):
        atrust_bypass.ensure_ip_rule()
    assert len(calls) == 1


def test_matches_image_repository_and_tracks_container_names(monkeypatch):
    rows = [
        {"ID": "first", "Names": "renamed-vpn", "Image": "hagb/docker-atrust:latest"},
        {"ID": "second", "Names": "new-vpn", "Image": "registry:5000/team/ATRUST-client:v2"},
        {"ID": "tag-only", "Names": "database", "Image": "redis:atrust"},
        {"ID": "namespace-only", "Names": "other", "Image": "atrust.example/team/other:latest"},
    ]
    monkeypatch.setattr(
        atrust_bypass, "command",
        lambda *args, **kwargs: SimpleNamespace(stdout="\n".join(json.dumps(row) for row in rows)),
    )

    assert atrust_bypass.matching_containers("atrust") == [
        ("first", "renamed-vpn"), ("second", "new-vpn"),
    ]
    rows[0] = {"ID": "replacement", "Names": "recreated-vpn", "Image": "hagb/docker-atrust"}
    assert atrust_bypass.matching_containers("atrust")[0] == ("replacement", "recreated-vpn")


def test_rejects_empty_or_invalid_image_match(monkeypatch):
    monkeypatch.setattr(atrust_bypass, "command", lambda *args, **kwargs: pytest.fail("Docker was queried"))
    for image in ("", " ", "../atrust"):
        with pytest.raises(ValueError):
            atrust_bypass.matching_containers(image)


def test_missing_container_is_not_an_error(monkeypatch):
    monkeypatch.setattr(atrust_bypass, "command", lambda *args, **kwargs: SimpleNamespace(stdout=""))
    assert atrust_bypass.container_identities("atrust", "bridge") == []


@pytest.mark.parametrize(
    "running,networks",
    [
        (False, {"bridge": {"IPAddress": "172.17.0.4", "MacAddress": "02:42:ac:11:00:04"}}),
        (True, {}),
        (True, {"bridge": {"IPAddress": "", "MacAddress": ""}}),
    ],
)
def test_unavailable_container_network_has_no_identity(monkeypatch, running, networks):
    info = [{"State": {"Running": running}, "NetworkSettings": {"Networks": networks}}]
    monkeypatch.setattr(atrust_bypass, "matching_containers", lambda image: [("container-id", "vpn")])
    monkeypatch.setattr(
        atrust_bypass, "command",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=json.dumps(info)),
    )
    assert atrust_bypass.container_identities("atrust", "bridge") == []


def test_multiple_matching_containers_have_independent_identities(monkeypatch):
    monkeypatch.setattr(
        atrust_bypass, "matching_containers",
        lambda image: [("first-id", "first-vpn"), ("second-id", "second-vpn")],
    )
    addresses = {
        "first-id": ("172.17.0.4", "02:42:ac:11:00:04"),
        "second-id": ("172.17.0.5", "02:42:ac:11:00:05"),
    }

    def inspect(*args, **kwargs):
        address, mac = addresses[args[-1]]
        info = [{"State": {"Running": True}, "NetworkSettings": {"Networks": {
            "bridge": {"IPAddress": address, "MacAddress": mac},
        }}}]
        return SimpleNamespace(returncode=0, stdout=json.dumps(info))

    monkeypatch.setattr(atrust_bypass, "command", inspect)
    result = atrust_bypass.container_identities("atrust", "bridge")
    assert result == [
        ("first-vpn", atrust_bypass.Identity(*addresses["first-id"])),
        ("second-vpn", atrust_bypass.Identity(*addresses["second-id"])),
    ]
    identities = [identity for _, identity in result]
    rules = atrust_bypass.nft_batch(identities, "docker0", False)
    assert atrust_bypass.rules_match(rules, identities, "docker0")
    assert not atrust_bypass.rules_match(rules, identities[:1], "docker0")
    assert not atrust_bypass.rules_match(rules, [], "docker0")


def test_container_removed_during_inspection_has_no_identity(monkeypatch):
    ids = iter([[("original-id", "vpn")], []])
    monkeypatch.setattr(atrust_bypass, "matching_containers", lambda image: next(ids))
    monkeypatch.setattr(
        atrust_bypass, "command",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stderr="No such container"),
    )
    assert atrust_bypass.container_identities("atrust", "bridge") == []


def test_replacement_during_inspection_is_discovered_immediately(monkeypatch):
    snapshots = iter([[("original-id", "old-vpn")], [("new-id", "new-vpn")]])
    monkeypatch.setattr(atrust_bypass, "matching_containers", lambda image: next(snapshots))
    address, mac = "172.17.0.5", "02:42:ac:11:00:05"

    def inspect(*args, **kwargs):
        if args[-1] == "original-id":
            return SimpleNamespace(returncode=1, stderr="No such container")
        info = [{"State": {"Running": True}, "NetworkSettings": {"Networks": {
            "bridge": {"IPAddress": address, "MacAddress": mac},
        }}}]
        return SimpleNamespace(returncode=0, stdout=json.dumps(info))

    monkeypatch.setattr(atrust_bypass, "command", inspect)
    assert atrust_bypass.container_identities("atrust", "bridge") == [
        ("new-vpn", atrust_bypass.Identity(address, mac)),
    ]


def test_repeated_recreation_does_not_replace_existing_rules(monkeypatch):
    snapshots = iter([[(f"container-{index}", "vpn")] for index in range(4)])
    monkeypatch.setattr(atrust_bypass, "matching_containers", lambda image: next(snapshots))

    def inspect(*args, **kwargs):
        assert args[:2] == ("/usr/bin/docker", "inspect")
        return SimpleNamespace(returncode=1, stderr="No such container")

    monkeypatch.setattr(atrust_bypass, "command", inspect)
    with pytest.raises(RuntimeError, match="持续变化"):
        atrust_bypass.reconcile("atrust", "bridge", "docker0")


def test_inspection_failure_is_not_treated_as_missing_container(monkeypatch):
    monkeypatch.setattr(atrust_bypass, "matching_containers", lambda image: [("container-id", "vpn")])
    monkeypatch.setattr(
        atrust_bypass, "command",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stderr="Docker unavailable"),
    )
    with pytest.raises(RuntimeError, match="Docker unavailable"):
        atrust_bypass.container_identities("atrust", "bridge")


def test_docker_daemon_failure_is_not_treated_as_missing_container(monkeypatch):
    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(atrust_bypass, "command", fail)
    with pytest.raises(subprocess.CalledProcessError):
        atrust_bypass.container_identities("atrust", "bridge")


def test_unavailable_container_removes_stale_matching_rules(monkeypatch):
    calls = []
    monkeypatch.setattr(atrust_bypass, "container_identities", lambda *args: [])
    monkeypatch.setattr(atrust_bypass, "table_contents", lambda: 'iifname "docker0"')
    monkeypatch.setattr(atrust_bypass, "ensure_ip_rule", lambda: None)
    monkeypatch.setattr(atrust_bypass, "command", lambda *args, **kwargs: calls.append((args, kwargs)))

    atrust_bypass.reconcile("atrust", "bridge", "docker0")

    assert len(calls) == 1
    batch = calls[0][1]["input_text"]
    assert "delete table inet stackpilot_atrust_bypass" in batch
    assert "add table inet stackpilot_atrust_bypass" in batch
    assert "iifname" not in batch


def test_service_stop_keeps_protection_for_live_restored_containers(monkeypatch):
    monkeypatch.setattr(
        sys, "argv",
        ["atrust_bypass.py", "--image", "atrust", "--network", "bridge", "--bridge", "docker0"],
    )
    monkeypatch.setattr(atrust_bypass.signal, "signal", lambda *args: None)

    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(atrust_bypass, "watch", interrupted)
    monkeypatch.setattr(atrust_bypass, "remove_rules", lambda: pytest.fail("protection was removed"))
    atrust_bypass.main()
