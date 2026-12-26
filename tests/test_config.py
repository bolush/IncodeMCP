import pytest

from incode_mcp.config import ConfigError, Settings

BASE = {
    "IMCP_ONEC_URL": "https://1c.test/buh/hs/imcp/",
    "IMCP_ONEC_USER": "ИИ_Чтение",
    "IMCP_ONEC_PASSWORD": "вымышленный-пароль-для-теста",
}


def env(**changes):
    result = dict(BASE)
    for key, value in changes.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = value
    return result


def test_valid_settings():
    settings = Settings.from_env(env())
    assert settings.onec_url == "https://1c.test/buh/hs/imcp"
    assert settings.read_only is True
    assert settings.http_host == "127.0.0.1"


def test_http_is_rejected():
    with pytest.raises(ConfigError, match="https"):
        Settings.from_env(env(IMCP_ONEC_URL="http://1c.test/buh/hs/imcp"))


def test_http_localhost_needs_explicit_flag():
    with pytest.raises(ConfigError):
        Settings.from_env(env(IMCP_ONEC_URL="http://localhost/buh/hs/imcp"))
    settings = Settings.from_env(env(IMCP_ONEC_URL="http://localhost/buh/hs/imcp", IMCP_ALLOW_HTTP_LOCALHOST="1"))
    assert settings.onec_url.startswith("http://localhost")


def test_http_flag_does_not_open_remote_hosts():
    with pytest.raises(ConfigError):
        Settings.from_env(env(IMCP_ONEC_URL="http://1c.test/buh/hs/imcp", IMCP_ALLOW_HTTP_LOCALHOST="1"))


def test_user_without_password_is_rejected():
    with pytest.raises(ConfigError, match="без пароля"):
        Settings.from_env(env(IMCP_ONEC_PASSWORD=""))
    with pytest.raises(ConfigError):
        Settings.from_env(env(IMCP_ONEC_PASSWORD=None))


def test_credentials_in_url_are_rejected():
    with pytest.raises(ConfigError):
        Settings.from_env(env(IMCP_ONEC_URL="https://user:secret@1c.test/buh/hs/imcp"))


def test_short_http_token_is_rejected():
    with pytest.raises(ConfigError):
        Settings.from_env(env(IMCP_HTTP_TOKEN="короткий"))
    assert Settings.from_env(env(IMCP_HTTP_TOKEN="x" * 32)).http_token == "x" * 32


def test_secrets_are_not_in_repr():
    settings = Settings.from_env(env(IMCP_HTTP_TOKEN="t" * 40))
    text = repr(settings)
    assert BASE["IMCP_ONEC_PASSWORD"] not in text
    assert "t" * 40 not in text


def test_read_only_switch():
    assert Settings.from_env(env(IMCP_READ_ONLY="0")).read_only is False
    assert Settings.from_env(env(IMCP_READ_ONLY="1")).read_only is True
    with pytest.raises(ConfigError):
        Settings.from_env(env(IMCP_READ_ONLY="может быть"))


def test_number_limits():
    with pytest.raises(ConfigError):
        Settings.from_env(env(IMCP_ONEC_TIMEOUT="0"))
    with pytest.raises(ConfigError):
        Settings.from_env(env(IMCP_ONEC_TIMEOUT="много"))
    assert Settings.from_env(env(IMCP_ONEC_TIMEOUT="10")).onec_timeout == 10.0


def test_env_file_is_read(tmp_path):
    from incode_mcp.config import read_env_file

    path = tmp_path / "settings.env"
    path.write_text("# вымышленные значения\n\nIMCP_ONEC_USER = бот\nIMCP_ONEC_PASSWORD=a=b=c\n", encoding="utf-8")
    assert read_env_file(str(path)) == {"IMCP_ONEC_USER": "бот", "IMCP_ONEC_PASSWORD": "a=b=c"}


def test_env_file_errors_do_not_show_content(tmp_path):
    from incode_mcp.config import ConfigError, read_env_file

    path = tmp_path / "settings.env"
    path.write_text("тайное-значение-без-имени\n", encoding="utf-8")
    with pytest.raises(ConfigError) as info:
        read_env_file(str(path))
    assert "тайное" not in str(info.value)
    with pytest.raises(ConfigError):
        read_env_file(str(tmp_path / "нет-такого.env"))
