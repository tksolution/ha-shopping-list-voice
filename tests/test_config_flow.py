"""Set-up dialog, re-authentication and options."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResultType

from custom_components.shopping_list_voice.api.client import Login
from custom_components.shopping_list_voice.api.exceptions import CannotConnect, InvalidAuth
from custom_components.shopping_list_voice.const import CONF_COUNT_UP, CONF_REFRESH_TOKEN, CONF_UID, DOMAIN

SIGN_IN = "custom_components.shopping_list_voice.config_flow.sign_in"
LOGIN = Login(uid="uid123", email="test@example.com", refresh_token="refresh-new")


@pytest.fixture(autouse=True)
def no_entry_setup():
    with patch("custom_components.shopping_list_voice.async_setup_entry", return_value=True):
        yield


async def test_user_flow(hass) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {}

    with patch(SIGN_IN, return_value=LOGIN) as sign_in:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: "  test@example.com ", CONF_PASSWORD: "secret"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "test@example.com"
    assert result["data"] == {CONF_EMAIL: "test@example.com", CONF_UID: "uid123", CONF_REFRESH_TOKEN: "refresh-new"}
    assert "secret" not in str(result["data"]), "the password must not be stored"
    assert sign_in.call_args.args[2:] == ("test@example.com", "secret")
    assert result["result"].unique_id == "uid123"


@pytest.mark.parametrize(
    ("error", "key"),
    [(InvalidAuth("x"), "invalid_auth"), (CannotConnect("x"), "cannot_connect"), (RuntimeError("x"), "unknown")],
)
async def test_user_flow_errors_and_recovery(hass, error, key) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    with patch(SIGN_IN, side_effect=error):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: "test@example.com", CONF_PASSWORD: "wrong"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}

    with patch(SIGN_IN, return_value=LOGIN):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: "test@example.com", CONF_PASSWORD: "secret"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_configured(hass, config_entry) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    with patch(SIGN_IN, return_value=LOGIN):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: "test@example.com", CONF_PASSWORD: "secret"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(hass, config_entry) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    with patch(SIGN_IN, return_value=LOGIN):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: "test@example.com", CONF_PASSWORD: "new-password"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data[CONF_REFRESH_TOKEN] == "refresh-new"
    assert "new-password" not in str(config_entry.data)


async def test_reauth_wrong_account(hass, config_entry) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    other = Login(uid="someone-else", email="other@example.com", refresh_token="x")
    with patch(SIGN_IN, return_value=other):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: "other@example.com", CONF_PASSWORD: "pw"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert config_entry.data[CONF_REFRESH_TOKEN] == "refresh"


async def test_options(hass, config_entry) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_COUNT_UP: False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {CONF_COUNT_UP: False}
