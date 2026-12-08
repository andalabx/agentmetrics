import pytest

from agentmetrics.http_client import HttpClient, validate_base_url


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8099",
        "http://127.0.0.1:8099",
        "http://[::1]:8099",
        "http://192.168.1.20:8099",
        "http://10.0.0.5",
        "http://172.16.4.2:8099",
        # Tailscale-style overlay address
        "http://100.101.102.103:8099",
        # compose service name
        "http://agentmetrics:8099",
        "http://metrics.internal:8099",
        "http://nas.local",
        "https://metrics.example.com",
        "https://metrics.example.com/v1",
    ],
)
def test_accepted_urls(url):
    assert validate_base_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://metrics.example.com",
        "http://8.8.8.8:8099",
        "http://93.184.216.34",
    ],
)
def test_plain_http_to_public_hosts_is_refused(url):
    with pytest.raises(ValueError, match="plain HTTP"):
        validate_base_url(url)


@pytest.mark.parametrize(
    "url", ["ftp://metrics.example.com", "file:///etc/passwd", "metrics.example.com", "http://", ""]
)
def test_non_http_or_hostless_urls_are_refused(url):
    with pytest.raises(ValueError, match="http"):
        validate_base_url(url)


def test_credentials_in_url_are_refused():
    with pytest.raises(ValueError, match="credentials"):
        validate_base_url("https://user:pw@metrics.example.com")


def test_explicit_opt_out_and_env_opt_out(monkeypatch):
    assert validate_base_url("http://metrics.example.com", allow_insecure=True)
    monkeypatch.setenv("AGENTMETRICS_ALLOW_INSECURE", "1")
    assert validate_base_url("http://metrics.example.com")


def test_http_client_validates_on_construction():
    with pytest.raises(ValueError):
        HttpClient(api_key="k", base_url="http://metrics.example.com")
    assert (
        HttpClient(api_key="k", base_url="https://metrics.example.com/v1/").base_url
        == "https://metrics.example.com"
    )
