from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


class ComposeLoader(yaml.SafeLoader):
    pass


def construct_override(loader, node):
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return loader.construct_scalar(node)


ComposeLoader.add_constructor("!override", construct_override)


def load_compose(name):
    return yaml.load((ROOT / name).read_text(), Loader=ComposeLoader)


def production():
    return load_compose("docker-compose.prod.yml")


def test_production_requires_secrets_instead_of_development_defaults():
    services = production()["services"]
    assert ":?" in services["db"]["environment"]["POSTGRES_PASSWORD"]
    assert ":?" in services["api"]["environment"]["DATABASE_URL"]
    assert ":?" in services["api"]["environment"]["JWT_SECRET"]
    assert ":?" in services["caddy"]["environment"]["DOMAIN"]
    text = (ROOT / "docker-compose.prod.yml").read_text()
    assert "development-only" not in text
    assert "comexstat:comexstat" not in text


def test_only_caddy_is_publicly_reachable_in_production():
    services = production()["services"]
    assert services["db"]["ports"] == []
    assert services["api"]["ports"] == ["127.0.0.1:8000:8000"]
    assert services["caddy"]["ports"] == ["80:80", "443:443", "443:443/udp"]


def test_forwarded_headers_are_trusted_only_from_the_compose_network():
    config = production()
    subnet = config["networks"]["default"]["ipam"]["config"][0]["subnet"]
    trusted = config["services"]["api"]["environment"]["FORWARDED_ALLOW_IPS"]
    assert trusted == subnet
    assert trusted != "*"


def test_caddy_terminates_https_for_the_configured_domain():
    caddyfile = (ROOT / "Caddyfile").read_text()
    assert "{$DOMAIN}" in caddyfile
    assert "reverse_proxy api:8000" in caddyfile
    volumes = production()["services"]["caddy"]["volumes"]
    assert "caddy-data:/data" in volumes
    assert "caddy-config:/config" in volumes


def test_production_services_restart_and_rotate_logs():
    for service in production()["services"].values():
        assert service["restart"] == "unless-stopped"
        assert service["logging"]["options"]["max-size"] == "10m"
        assert service["logging"]["options"]["max-file"] == "3"


def test_api_healthcheck_probes_the_health_route():
    healthcheck = production()["services"]["api"]["healthcheck"]
    assert "/health" in " ".join(healthcheck["test"])


def test_scheduled_collection_settings_reach_the_api_container():
    environment = production()["services"]["api"]["environment"]
    for name in (
        "COLLECT_NCM_CODES",
        "COLLECT_FLOWS",
        "COLLECT_MONTHS",
        "COLLECT_LAG_MONTHS",
        "COLLECT_WRITER_EMAIL",
    ):
        assert name in environment
    assert environment["COLLECT_NCM_CODES"] == "${COLLECT_NCM_CODES:-}"
