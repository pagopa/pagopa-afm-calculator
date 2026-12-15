"""Invalidate the afm-calculator cache: ``GET <apim>/afm/calculator-service/v1/configuration/cache/refresh``.

The call goes through Azure API Management, which needs a subscription key sent as
``Ocp-Apim-Subscription-Key: <key>;product=afm-calculator``. The key is a secret: it is read
only from the environment variable ``AFM_CALCULATOR_SUBSCRIPTION_KEY`` and is never printed.
"""
import os
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Optional

from .config import ConfigError

SUBSCRIPTION_KEY_ENV = "AFM_CALCULATOR_SUBSCRIPTION_KEY"
APIM_PRODUCT = "afm-calculator"
_PATH = "/afm/calculator-service/v1/configuration/cache/refresh"

# One APIM host per environment (PROD has no environment segment in the host name).
CACHE_REFRESH_URLS = {
    "DEV": "https://api.dev.platform.pagopa.it" + _PATH,
    "UAT": "https://api.uat.platform.pagopa.it" + _PATH,
    "PROD": "https://api.platform.pagopa.it" + _PATH,
}


class CacheRefreshError(Exception):
    """The cache refresh call failed."""


def resolve_cache_settings(env: str, url_override: Optional[str] = None,
                           environ: Mapping[str, str] = os.environ) -> tuple[str, str]:
    """Return ``(full_url, subscription_key)`` for ``env`` or raise ``ConfigError``.

    ``url_override`` replaces the environment URL (e.g. a local instance for tests).
    """
    key = (environ.get(SUBSCRIPTION_KEY_ENV) or "").strip()
    if not key:
        raise ConfigError("Environment variable %s is not set (APIM subscription key)." % SUBSCRIPTION_KEY_ENV)
    try:
        url = url_override or CACHE_REFRESH_URLS[env.upper()]
    except KeyError:
        raise ConfigError("No cache refresh URL for environment %r" % env)
    return url, key


def refresh_cache(url: str, subscription_key: str, opener=urllib.request.urlopen, timeout: float = 30.0) -> int:
    """GET the refresh endpoint; return the HTTP status. ``opener`` is injectable for tests.

    Error messages never include the subscription key.
    """
    request = urllib.request.Request(url, method="GET")
    request.add_header("Ocp-Apim-Subscription-Key", "%s;product=%s" % (subscription_key, APIM_PRODUCT))
    try:
        with opener(request, timeout=timeout) as response:
            status = response.status
    except urllib.error.HTTPError as error:
        raise CacheRefreshError("Cache refresh failed: HTTP %s" % error.code)
    except (urllib.error.URLError, OSError) as error:
        raise CacheRefreshError("Cache refresh failed: %s" % error)
    if not 200 <= status < 300:
        raise CacheRefreshError("Cache refresh failed: HTTP %s" % status)
    return status
