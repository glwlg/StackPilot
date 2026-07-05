from pathlib import Path
import re


def test_runtime_image_uses_host_mounted_docker_cli_and_compose_plugin():
    dockerfile = Path("Dockerfile").read_text(encoding="utf-8")
    compose = Path("docker-compose.yml").read_text(encoding="utf-8")

    assert re.search(r"FROM\s+python:3\.12-slim", dockerfile)
    assert re.search(
        r"apt-get\s+install\s+-y\s+--no-install-recommends[\s\S]*\bca-certificates\b[\s\S]*\bcurl\b[\s\S]*\bsystemd\b",
        dockerfile,
    )
    assert re.search(r"install\s+-m\s+0755\s+-d\s+/usr/libexec/docker/cli-plugins", dockerfile)
    assert "download.docker.com" not in dockerfile
    assert "/etc/apt/keyrings/docker.asc" not in dockerfile
    assert "/etc/apt/sources.list.d/docker.list" not in dockerfile
    assert "docker-ce-cli" not in dockerfile
    assert "docker-compose-plugin" not in dockerfile
    assert not re.search(r"apt-get\s+install[\s\S]*\bdocker-ce\b", dockerfile)
    assert "containerd.io" not in dockerfile
    assert "rm -rf /var/lib/apt/lists/*" in dockerfile
    assert "- /usr/bin/docker:/usr/bin/docker:ro" in compose
    assert (
        "- /usr/libexec/docker/cli-plugins/docker-compose:"
        "/usr/libexec/docker/cli-plugins/docker-compose:ro"
    ) in compose
