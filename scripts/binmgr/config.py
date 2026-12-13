"""Static configuration: environments, environment variable names and exit codes.

Nothing here talks to Azure; it only maps user input (``--env``) to names and
reads the credentials from the process environment.
"""
import os
from collections.abc import Mapping
from typing import Optional

# One storage account (and therefore one connection string) exists per environment.
# The table name encodes the environment: pagopa<d|u|p>weuafmsaissuerrangetable.
ENVIRONMENTS = {
    "DEV": "pagopadweuafmsaissuerrangetable",
    "UAT": "pagopauweuafmsaissuerrangetable",
    "PROD": "pagopapweuafmsaissuerrangetable",
}

# The connection string is only read from the environment, never from a file or a flag,
# so that it does not end up in shell history or in the repository.
CONNECTION_STRING_ENV = "AZURE_STORAGE_CONNECTION_STRING"

# Blob container (inside the environment's own storage account) holding the backups.
DEFAULT_BACKUP_CONTAINER = "bin-table-backups"

# Exit codes are part of the contract with future pipelines: do not renumber them.
EXIT_OK = 0
EXIT_ERROR = 1            # runtime error (Azure failure, missing credentials, ...)
EXIT_INVALID_INPUT = 2    # the input did not validate; nothing was written
EXIT_ABORTED = 130        # the user declined the confirmation prompt


class ConfigError(Exception):
    """Raised when the configuration (environment, credentials, URL) is unusable."""


def table_name_for(env: str, override: Optional[str] = None) -> str:
    """Return the table name for ``env`` (case-insensitive), or ``override`` if given."""
    if override:
        return override
    try:
        return ENVIRONMENTS[env.upper()]
    except (KeyError, AttributeError):
        raise ConfigError(
            "Unknown environment %r (expected one of: %s)" % (env, ", ".join(ENVIRONMENTS))
        )


def get_connection_string(environ: Mapping[str, str] = os.environ) -> str:
    """Return the Azure Storage connection string or raise ``ConfigError``."""
    value = environ.get(CONNECTION_STRING_ENV)
    if not value:
        raise ConfigError("Environment variable %s is not set." % CONNECTION_STRING_ENV)
    return value


def account_name(connection_string: str) -> str:
    """Extract ``AccountName`` from a connection string (shown in confirmation prompts)."""
    for part in connection_string.split(";"):
        key, _, value = part.partition("=")
        if key.strip() == "AccountName" and value:
            return value.strip()
    return "unknown"
