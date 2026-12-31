import urllib.error

import pytest

from binmgr import cache
from binmgr.config import ConfigError


class FakeResponse:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def make_opener(status=200, raises=None):
    calls = []

    def opener(request, timeout=None):
        calls.append(request)
        if raises:
            raise raises
        return FakeResponse(status)

    opener.calls = calls
    return opener


def test_environment_urls_match_the_apim_specification():
    assert cache.CACHE_REFRESH_URLS == {
        "DEV": "https://api.dev.platform.pagopa.it/afm/calculator-service/v1/configuration/cache/refresh",
        "UAT": "https://api.uat.platform.pagopa.it/afm/calculator-service/v1/configuration/cache/refresh",
        "PROD": "https://api.platform.pagopa.it/afm/calculator-service/v1/configuration/cache/refresh",
    }


def test_sends_a_get_with_the_subscription_key_and_product():
    opener = make_opener(200)
    status = cache.refresh_cache(cache.CACHE_REFRESH_URLS["UAT"], "KEY123", opener=opener)
    (request,) = opener.calls
    assert status == 200
    assert request.get_method() == "GET" and request.data is None
    assert request.full_url == cache.CACHE_REFRESH_URLS["UAT"]
    assert request.get_header("Ocp-apim-subscription-key") == "KEY123;product=afm-calculator"


def test_non_2xx_status_raises_without_leaking_the_key():
    with pytest.raises(cache.CacheRefreshError) as error:
        cache.refresh_cache("https://x", "KEY123", opener=make_opener(500))
    assert "KEY123" not in str(error.value)


def test_http_error_and_network_error_raise():
    err = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
    with pytest.raises(cache.CacheRefreshError):
        cache.refresh_cache("https://x", "k", opener=make_opener(raises=err))
    with pytest.raises(cache.CacheRefreshError):
        cache.refresh_cache("https://x", "k", opener=make_opener(raises=urllib.error.URLError("down")))


def test_resolve_settings_uses_the_environment_url_and_requires_the_key():
    env = {cache.SUBSCRIPTION_KEY_ENV: "k"}
    assert cache.resolve_cache_settings("prod", None, env) == (cache.CACHE_REFRESH_URLS["PROD"], "k")
    assert cache.resolve_cache_settings("Dev", None, env)[0] == cache.CACHE_REFRESH_URLS["DEV"]
    with pytest.raises(ConfigError) as error:
        cache.resolve_cache_settings("uat", None, {})
    assert cache.SUBSCRIPTION_KEY_ENV in str(error.value)
    with pytest.raises(ConfigError):
        cache.resolve_cache_settings("uat", None, {cache.SUBSCRIPTION_KEY_ENV: "  "})


def test_url_override_replaces_the_environment_url():
    env = {cache.SUBSCRIPTION_KEY_ENV: "k"}
    assert cache.resolve_cache_settings("uat", "http://localhost:8080/x", env)[0] == "http://localhost:8080/x"
