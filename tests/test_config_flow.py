"""Unit tests for the config flow: sign-in by password or token, reconfigure, reauth.

Home Assistant is not loaded: the flow is built by hand and the cloud is mocked.
"""

import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import ANY, AsyncMock, MagicMock, patch

from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from custom_components.intelbras_allo import config_flow
from custom_components.intelbras_allo.api import AlloAuthError, AlloError, AlloSession
from custom_components.intelbras_allo.config_flow import AlloConfigFlow
from custom_components.intelbras_allo.const import DOMAIN

SN = "SN1"
HOST = "apis-us-west.cloudedge360.com"
USER_ID = "1001"
TOKEN = "test-token"
EMAIL = "user@example.com"
PASSWORD = "test-password"
SESSION = AlloSession(HOST, USER_ID, TOKEN)
# A saved server name outside the cloud suffix.
OUTSIDE_HOST = "cloud.example.org"

# An entry saved with a token has no e-mail; an account entry also keeps them.
TOKEN_ENTRY_DATA = {
    "api_host": HOST,
    "user_id": "1000",
    "user_token": "old-token",
    "sn": SN,
}
ACCOUNT_ENTRY_DATA = {
    "email": "old@example.com",
    "country_code": "BR",
    "phone_code": "55",
    **TOKEN_ENTRY_DATA,
}
# Input of the password form, with the spacing and "+" that the form may carry.
PASSWORD_FORM = {
    "email": EMAIL,
    "password": PASSWORD,
    "country_code": " br ",
    "phone_code": "+55",
}
TOKEN_FORM = {"user_id": USER_ID, "user_token": TOKEN, "api_host": HOST}
# Data that a token session stores: no e-mail, no country or phone code.
TOKEN_DATA = {"api_host": HOST, "user_id": USER_ID, "user_token": TOKEN, "sn": SN}
# Data that a password session stores: normalized codes, and no password.
ACCOUNT_DATA = {
    "email": EMAIL,
    "country_code": "BR",
    "phone_code": "55",
    **TOKEN_DATA,
}


class TestConfigFlow(unittest.IsolatedAsyncioTestCase):
    """Drive the config flow steps against a mocked cloud."""

    def setUp(self) -> None:
        self.login = self._patch(
            config_flow, "async_login", new=AsyncMock(return_value=SESSION)
        )
        self._patch(config_flow, "async_get_clientsession", new=MagicMock())
        self.client = MagicMock()
        self.client.async_list_devices = AsyncMock(return_value={SN: "Gate"})
        self.client.async_get_shadow = AsyncMock(return_value={})
        self.client.async_get_push_config = AsyncMock(return_value={})
        self.client_cls = self._patch(
            config_flow, "MeariAlloClient", new=MagicMock(return_value=self.client)
        )

    def _patch(self, target: object, attribute: str, **kwargs: Any) -> Any:
        """Patch one attribute until the test ends and return the replacement."""
        patcher = patch.object(target, attribute, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def _make_flow(
        self, source: str, entry: SimpleNamespace | None = None
    ) -> AlloConfigFlow:
        """Build a flow as Home Assistant does, with the entry lookups stubbed."""
        flow = AlloConfigFlow()
        flow.hass = MagicMock()
        flow.context = {"source": source}
        flow.flow_id = "test"
        flow.handler = DOMAIN
        self._patch(flow, "async_set_unique_id", new=AsyncMock())
        self._patch(flow, "_abort_if_unique_id_configured", new=MagicMock())
        self._patch(flow, "_get_reauth_entry", new=MagicMock(return_value=entry))
        self._patch(flow, "_get_reconfigure_entry", new=MagicMock(return_value=entry))
        self._patch(
            flow,
            "async_update_reload_and_abort",
            new=MagicMock(return_value={"type": "abort", "reason": "done"}),
        )
        return flow

    def _assert_menu(self, result: Any, step_id: str) -> None:
        self.assertEqual(result["type"], FlowResultType.MENU)
        self.assertEqual(result["step_id"], step_id)
        self.assertEqual(result["menu_options"], ["password", "token"])

    def _suggested_values(self, result: Any) -> dict[str, Any]:
        """Return the form fields that carry a suggested value, by field name."""
        suggested: dict[str, Any] = {}
        for key in result["data_schema"].schema:
            if key.description is None:
                continue
            self.assertEqual(set(key.description), {"suggested_value"})
            suggested[key.schema] = key.description["suggested_value"]
        return suggested

    async def test_entry_points_show_the_sign_in_menu(self) -> None:
        """The user, reconfigure and reauth steps offer password or token."""
        self._assert_menu(await self._make_flow(SOURCE_USER).async_step_user(), "user")
        self._assert_menu(
            await self._make_flow(SOURCE_RECONFIGURE).async_step_reconfigure(),
            "reconfigure",
        )
        self._assert_menu(
            await self._make_flow(SOURCE_REAUTH).async_step_reauth({}),
            "reauth_confirm",
        )

    async def test_password_creates_the_entry_without_the_password(self) -> None:
        """A password sign-in with one device stores the session, not the password."""
        flow = self._make_flow(SOURCE_USER)
        result = await flow.async_step_password(PASSWORD_FORM)
        self.assertEqual(result["type"], FlowResultType.CREATE_ENTRY)
        self.assertEqual(result["data"], ACCOUNT_DATA)
        self.assertNotIn(PASSWORD, result["data"].values())
        self.login.assert_awaited_once_with(ANY, EMAIL, PASSWORD, "BR", "55")

    async def test_token_creates_the_entry_without_signing_in(self) -> None:
        """A token with one device is probed and stored; no login happens."""
        flow = self._make_flow(SOURCE_USER)
        result = await flow.async_step_token(TOKEN_FORM)
        self.assertEqual(result["type"], FlowResultType.CREATE_ENTRY)
        self.assertEqual(result["data"], TOKEN_DATA)
        self.client.async_get_push_config.assert_awaited_once()
        self.login.assert_not_awaited()

    async def test_rejected_token_shows_the_token_form(self) -> None:
        """A token that the cloud refuses keeps the flow on the token form."""
        self.client.async_get_push_config.side_effect = AlloAuthError("rejected")
        flow = self._make_flow(SOURCE_USER)
        result = await flow.async_step_token(TOKEN_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "token")
        self.assertEqual(result["errors"], {"base": "invalid_token"})
        self.client.async_list_devices.assert_not_awaited()

    async def test_host_outside_the_cloud_is_rejected(self) -> None:
        """Only cloud server names are accepted, and no client is built for them."""
        for host in ("evil.example.com", "evil.com/x.cloudedge360.com"):
            with self.subTest(host=host):
                flow = self._make_flow(SOURCE_USER)
                result = await flow.async_step_token({**TOKEN_FORM, "api_host": host})
                self.assertEqual(result["type"], FlowResultType.FORM)
                self.assertEqual(result["errors"], {"base": "invalid_host"})
        self.client_cls.assert_not_called()

    async def test_token_with_a_space_or_no_user_id_is_rejected(self) -> None:
        """A token with a space inside, or an empty user ID, is refused early."""
        bad_forms = (
            {**TOKEN_FORM, "user_token": "test token"},
            {**TOKEN_FORM, "user_id": ""},
        )
        for form in bad_forms:
            with self.subTest(form=form):
                flow = self._make_flow(SOURCE_USER)
                result = await flow.async_step_token(form)
                self.assertEqual(result["errors"], {"base": "invalid_token"})
        self.client_cls.assert_not_called()

    async def test_reconfigure_with_password_replaces_the_session(self) -> None:
        """The account lists the doorbell, so the entry gets the new session."""
        entry = SimpleNamespace(data=ACCOUNT_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_password(PASSWORD_FORM)
        self.assertEqual(result["reason"], "done")
        flow.async_update_reload_and_abort.assert_called_once()
        args, kwargs = flow.async_update_reload_and_abort.call_args
        self.assertIs(args[0], entry)
        self.assertEqual(kwargs["data"], ACCOUNT_DATA)

    async def test_reconfigure_with_token_drops_the_account_keys(self) -> None:
        """A token session replaces the e-mail and codes of an account entry."""
        entry = SimpleNamespace(data=ACCOUNT_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_token(TOKEN_FORM)
        self.assertEqual(result["reason"], "done")
        flow.async_update_reload_and_abort.assert_called_once()
        _, kwargs = flow.async_update_reload_and_abort.call_args
        self.assertEqual(kwargs["data"], TOKEN_DATA)

    async def test_reconfigure_rejects_an_account_without_the_doorbell(self) -> None:
        """An account that does not list the entry's doorbell is refused."""
        self.client.async_list_devices.return_value = {"OTHER": "x"}
        entry = SimpleNamespace(data=ACCOUNT_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_password(PASSWORD_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "password")
        self.assertEqual(result["errors"], {"base": "wrong_account"})
        flow.async_update_reload_and_abort.assert_not_called()

    async def test_reconfigure_updates_when_the_account_lists_nothing(self) -> None:
        """With an empty device list, a readable doorbell still updates the entry."""
        self.client.async_list_devices.return_value = {}
        entry = SimpleNamespace(data=ACCOUNT_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_password(PASSWORD_FORM)
        self.assertEqual(result["reason"], "done")
        flow.async_update_reload_and_abort.assert_called_once()

    async def test_reconfigure_reports_an_unreadable_doorbell(self) -> None:
        """A shadow read that fails with a cloud error shows cannot_read_device."""
        self.client.async_get_shadow.side_effect = AlloError("timeout")
        entry = SimpleNamespace(data=TOKEN_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_token(TOKEN_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["errors"], {"base": "cannot_read_device"})
        flow.async_update_reload_and_abort.assert_not_called()

    async def test_reauth_password_form_opens_without_input(self) -> None:
        """The password form opens with no input and no error."""
        entry = SimpleNamespace(data=TOKEN_ENTRY_DATA)
        flow = self._make_flow(SOURCE_REAUTH, entry)
        result = await flow.async_step_password()
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "password")
        self.assertEqual(result["errors"], {})

    async def test_reauth_token_updates_the_entry(self) -> None:
        """A good token session replaces the rejected one in the entry."""
        entry = SimpleNamespace(data=TOKEN_ENTRY_DATA)
        flow = self._make_flow(SOURCE_REAUTH, entry)
        result = await flow.async_step_token(TOKEN_FORM)
        self.assertEqual(result["reason"], "done")
        flow.async_update_reload_and_abort.assert_called_once()
        args, kwargs = flow.async_update_reload_and_abort.call_args
        self.assertIs(args[0], entry)
        self.assertEqual(kwargs["data"], TOKEN_DATA)

    async def test_reauth_token_refused_by_shadow_shows_invalid_token(self) -> None:
        """A token that the doorbell read refuses keeps the token form open."""
        self.client.async_get_shadow.side_effect = AlloAuthError("rejected")
        entry = SimpleNamespace(data=TOKEN_ENTRY_DATA)
        flow = self._make_flow(SOURCE_REAUTH, entry)
        result = await flow.async_step_token(TOKEN_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "token")
        self.assertEqual(result["errors"], {"base": "invalid_token"})
        flow.async_update_reload_and_abort.assert_not_called()

    async def test_reconfigure_token_form_prefills_user_id_and_host_only(self) -> None:
        """The token form suggests the saved user ID and host, never the token."""
        entry = SimpleNamespace(data=TOKEN_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_token()
        suggested: dict[str, Any] = {}
        for key in result["data_schema"].schema:
            if key.description is None:
                continue
            self.assertEqual(set(key.description), {"suggested_value"})
            suggested[key.schema] = key.description["suggested_value"]
        self.assertEqual(suggested, {"user_id": "1000", "api_host": HOST})

    async def test_reconfigure_token_probe_error_shows_cannot_connect(self) -> None:
        """A token the cloud cannot check on reconfigure keeps the form open."""
        self.client.async_get_push_config.side_effect = AlloError("timeout")
        entry = SimpleNamespace(data=TOKEN_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_token(TOKEN_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "token")
        self.assertEqual(result["errors"], {"base": "cannot_connect"})
        flow.async_update_reload_and_abort.assert_not_called()

    async def test_reconfigure_token_refused_by_probe_is_invalid_token(self) -> None:
        """A token that the cloud refuses on reconfigure keeps the form open."""
        self.client.async_get_push_config.side_effect = AlloAuthError("rejected")
        entry = SimpleNamespace(data=TOKEN_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_token(TOKEN_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "token")
        self.assertEqual(result["errors"], {"base": "invalid_token"})
        flow.async_update_reload_and_abort.assert_not_called()

    async def test_lookalike_cloud_hosts_are_rejected(self) -> None:
        """Names that only look like the cloud suffix are refused, with no client."""
        for host in (
            "evilcloudedge360.com",
            "cloudedge360.com.evil.example",
            "cloudedge360.com",
        ):
            with self.subTest(host=host):
                flow = self._make_flow(SOURCE_USER)
                result = await flow.async_step_token({**TOKEN_FORM, "api_host": host})
                self.assertEqual(result["type"], FlowResultType.FORM)
                self.assertEqual(result["errors"], {"base": "invalid_host"})
        self.client_cls.assert_not_called()

    async def test_reconfigure_keeps_the_saved_host_outside_the_suffix(self) -> None:
        """An entry that already uses another server name may keep that name."""
        entry = SimpleNamespace(data={**TOKEN_ENTRY_DATA, "api_host": OUTSIDE_HOST})
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_token({**TOKEN_FORM, "api_host": OUTSIDE_HOST})
        self.assertEqual(result["reason"], "done")
        flow.async_update_reload_and_abort.assert_called_once()
        args, kwargs = flow.async_update_reload_and_abort.call_args
        self.assertIs(args[0], entry)
        self.assertEqual(kwargs["data"], {**TOKEN_DATA, "api_host": OUTSIDE_HOST})

    async def test_reconfigure_refuses_another_host_outside_the_suffix(self) -> None:
        """A saved outside server name does not allow another outside name."""
        entry = SimpleNamespace(data={**TOKEN_ENTRY_DATA, "api_host": OUTSIDE_HOST})
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_token(
            {**TOKEN_FORM, "api_host": "cloud.example.net"}
        )
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["errors"], {"base": "invalid_host"})
        flow.async_update_reload_and_abort.assert_not_called()
        self.client_cls.assert_not_called()

    async def test_reconfigure_password_form_suggests_account_fields(self) -> None:
        """The password form prefills e-mail and codes, and never the password."""
        entry = SimpleNamespace(data=ACCOUNT_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_password()
        self.assertEqual(
            self._suggested_values(result),
            {"email": "old@example.com", "country_code": "BR", "phone_code": "55"},
        )
        self.login.side_effect = AlloAuthError("rejected")
        result = await flow.async_step_password(PASSWORD_FORM)
        self.assertEqual(result["errors"], {"base": "invalid_auth"})
        suggested = self._suggested_values(result)
        self.assertEqual(set(suggested), {"email", "country_code", "phone_code"})
        self.assertNotIn("password", suggested)

    async def test_reauth_password_adds_account_keys_to_a_token_entry(self) -> None:
        """Signing in again adds the e-mail and codes to a token entry."""
        entry = SimpleNamespace(data=TOKEN_ENTRY_DATA)
        flow = self._make_flow(SOURCE_REAUTH, entry)
        result = await flow.async_step_password(PASSWORD_FORM)
        self.assertEqual(result["reason"], "done")
        flow.async_update_reload_and_abort.assert_called_once()
        args, kwargs = flow.async_update_reload_and_abort.call_args
        self.assertIs(args[0], entry)
        self.assertEqual(kwargs["data"], ACCOUNT_DATA)

    async def test_reconfigure_password_login_refused_is_invalid_auth(self) -> None:
        """A password that the cloud refuses keeps the password form open."""
        self.login.side_effect = AlloAuthError("rejected")
        entry = SimpleNamespace(data=ACCOUNT_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_password(PASSWORD_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "password")
        self.assertEqual(result["errors"], {"base": "invalid_auth"})
        flow.async_update_reload_and_abort.assert_not_called()

    async def test_reconfigure_password_login_error_is_cannot_connect(self) -> None:
        """A login that fails with a cloud error keeps the password form open."""
        self.login.side_effect = AlloError("timeout")
        entry = SimpleNamespace(data=ACCOUNT_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_password(PASSWORD_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "password")
        self.assertEqual(result["errors"], {"base": "cannot_connect"})
        flow.async_update_reload_and_abort.assert_not_called()

    async def test_reconfigure_password_shadow_refused_is_invalid_auth(self) -> None:
        """A good login with a refused doorbell read keeps the password form open."""
        self.client.async_get_shadow.side_effect = AlloAuthError("rejected")
        entry = SimpleNamespace(data=ACCOUNT_ENTRY_DATA)
        flow = self._make_flow(SOURCE_RECONFIGURE, entry)
        result = await flow.async_step_password(PASSWORD_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "password")
        self.assertEqual(result["errors"], {"base": "invalid_auth"})
        flow.async_update_reload_and_abort.assert_not_called()

    async def test_user_token_probe_error_shows_cannot_connect(self) -> None:
        """A token that cannot be checked on setup keeps the token form open."""
        self.client.async_get_push_config.side_effect = AlloError("timeout")
        flow = self._make_flow(SOURCE_USER)
        result = await flow.async_step_token(TOKEN_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "token")
        self.assertEqual(result["errors"], {"base": "cannot_connect"})
        self.client.async_list_devices.assert_not_awaited()

    async def test_user_token_with_two_devices_asks_which_one(self) -> None:
        """An account with several doorbells opens the device step."""
        self.client.async_list_devices.return_value = {SN: "Gate", "SN2": "Hall"}
        flow = self._make_flow(SOURCE_USER)
        result = await flow.async_step_token(TOKEN_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "device")

    async def test_user_token_with_no_devices_asks_for_the_serial(self) -> None:
        """An account that lists no doorbell opens the serial step."""
        self.client.async_list_devices.return_value = {}
        flow = self._make_flow(SOURCE_USER)
        result = await flow.async_step_token(TOKEN_FORM)
        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "serial")

    async def test_token_is_stored_stripped_and_host_normalized(self) -> None:
        """Padding around the token and the server name is dropped on save."""
        flow = self._make_flow(SOURCE_USER)
        result = await flow.async_step_token(
            {
                **TOKEN_FORM,
                "user_token": " tok ",
                "api_host": " HTTPS://APIS-US-WEST.CLOUDEDGE360.COM/ ",
            }
        )
        self.assertEqual(result["type"], FlowResultType.CREATE_ENTRY)
        self.assertEqual(result["data"], {**TOKEN_DATA, "user_token": "tok"})

    async def test_non_ascii_or_control_token_is_invalid_token(self) -> None:
        """Non-ASCII or control characters in the token are refused early."""
        for token in ("tök", "to\x07k"):
            with self.subTest(token=token):
                flow = self._make_flow(SOURCE_USER)
                result = await flow.async_step_token(
                    {**TOKEN_FORM, "user_token": token}
                )
                self.assertEqual(result["type"], FlowResultType.FORM)
                self.assertEqual(result["errors"], {"base": "invalid_token"})
        self.client_cls.assert_not_called()


if __name__ == "__main__":
    unittest.main()
