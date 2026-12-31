import pytest

from binmgr import config


def test_table_name_for_is_case_insensitive():
    assert config.table_name_for("prod") == "pagopapweuafmsaissuerrangetable"
    assert config.table_name_for("DEV") == "pagopadweuafmsaissuerrangetable"
    assert config.table_name_for("Uat") == "pagopauweuafmsaissuerrangetable"


def test_table_name_override_wins():
    assert config.table_name_for("prod", "custom") == "custom"


def test_unknown_env_raises():
    with pytest.raises(config.ConfigError):
        config.table_name_for("staging")


def test_missing_connection_string_raises():
    with pytest.raises(config.ConfigError):
        config.get_connection_string({})


def test_connection_string_is_read_from_environment():
    env = {config.CONNECTION_STRING_ENV: "abc"}
    assert config.get_connection_string(env) == "abc"


def test_account_name_extraction():
    cs = "DefaultEndpointsProtocol=https;AccountName=stfoo;AccountKey=x"
    assert config.account_name(cs) == "stfoo"
    assert config.account_name("nothing") == "unknown"
