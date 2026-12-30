# Chore: Change the credentials of an entry and accept a session token

## Chore Description

Two related changes to how the integration obtains its cloud session.

1. **Change the account without removing the integration.** Today the only way to change the e-mail or password of a config entry is to delete it and add it again, which loses the entity customizations. Add a reconfigure flow (**Reconfigure** in the entry menu) that replaces the session of the existing entry, for the same account or another one that can see the same doorbell.
2. **Optionally provide a session token instead of e-mail and password.** The user can choose between signing in and entering an existing session, in the initial setup, in reconfigure and in reauthentication.

A token alone is not enough. Every authenticated call needs three values: the server host, the user ID and the token (`api.py`, `MeariAlloClient`). The user ID cannot be derived from the token, and the host is normally found from the e-mail. The token form therefore asks for **user ID, session token and server**, with the server prefilled.

Behavior after the change:

| Entry point | Steps | Result |
|---|---|---|
| Add integration | menu (password or token), credentials, device discovery as today | New entry |
| Reconfigure | menu, credentials, check that the new session can read the configured doorbell | Same entry, new session, reload |
| Reauthentication | menu, credentials, same check | Same entry, new session, reload |

Out of scope: storing the password, changing the doorbell (serial number) of an entry, showing the current token, and extracting a token from the Allo app.

## Relevant Files

- `custom_components/intelbras_allo/config_flow.py`: all the flow changes. Today `async_step_user` is the password form, `async_step_reauth_confirm` asks only for the password and does not check that the account can see the doorbell, and there is no `async_step_reconfigure`.
- `custom_components/intelbras_allo/const.py`: `DEFAULT_API_HOST` (defined, currently unused) becomes the default of the server field. All entry data keys already exist.
- `custom_components/intelbras_allo/api.py`: `async_get_shadow` puts the client error text in its exception, and the shadow URL carries the token in the query string. `config_flow.py` logs that exception.
- `custom_components/intelbras_allo/__init__.py`: read only. It builds the client from `api_host`, `user_id`, `user_token` and `sn`, so it needs no change. It registers no update listener, so `async_update_reload_and_abort` is safe.
- `custom_components/intelbras_allo/strings.json`, `translations/en.json`, `translations/pt-BR.json`: new steps, menu options, errors and abort reason.
- `custom_components/intelbras_allo/manifest.json`: version 0.11.0.
- `README.md`, `ARCHITECTURE.md`, `CHANGELOG.md`: document the new flows.
- `tests/test_api.py`: existing tests of the client; add the error message case.

### New Files

- `tests/test_config_flow.py`: unit tests of the flow steps. The repository has no Home Assistant test harness, so build the flow object directly and patch `async_login`, `MeariAlloClient`, `async_get_clientsession` and the base class helpers, in the style of the fakes in `tests/test_messages.py`.

## Step by Step Tasks

### [x] 1. Keep the token out of error messages

- In `api.py` `async_get_shadow`, raise `AlloError(f"Cloud request failed: {type(err).__name__}")`, as `_request_json` does, and drop the response text from the "Unexpected cloud response" message.
- Add a test in `tests/test_api.py`: a client error whose text contains the token does not reach the `AlloError` message.

### [x] 2. Split the flow into a menu and two credential steps

In `config_flow.py`:

- `async_step_user` returns `async_show_menu(step_id="user", menu_options=["password", "token"])`.
- `async_step_password` holds the current e-mail, password, country and phone code form. Normalise the values as today. When the source is reconfigure or reauth, prefill e-mail, country and phone code from the entry with `add_suggested_values_to_schema`. Never prefill the password.
- `async_step_token` asks for `user_id`, `user_token` (password selector) and `api_host`. Prefill `user_id` and `api_host` from the entry when there is one, and `api_host` with `DEFAULT_API_HOST` otherwise. Never prefill the token. Strip all values and reject an empty one.
- Normalise the host (strip spaces, `https://` and the trailing slash, lower case). Accept only names under `cloudedge360.com`, or the host already saved in the entry; otherwise show `invalid_host`. The token is sent to this host, so a typo must not reach a third party.
- A token session sets `self._session = AlloSession(host, user_id, token)` and `self._account = {}`.

### [x] 3. Continue according to the source

- Move the discovery code of the current `async_step_user` (list devices, create, pick or ask for the serial number) into one method used by both credential steps when the source is user.
- For a token in the user source, first probe it with `async_get_push_config()`: `AlloAuthError` shows `invalid_token`, another `AlloError` shows `cannot_connect`. This is needed because `async_list_devices` swallows rejections and would send a bad token to the serial number step.
- For reconfigure and reauth, add one method that:
  - takes the entry from `_get_reconfigure_entry()` or `_get_reauth_entry()`;
  - lists the devices and returns `wrong_account` when the list is not empty and lacks the entry serial number;
  - reads `async_get_shadow(sn)`: `AlloAuthError` shows `invalid_auth` or `invalid_token`, another `AlloError` shows `cannot_read_device`;
  - calls `async_update_reload_and_abort(entry, data={**self._account, CONF_API_HOST: ..., CONF_USER_ID: ..., CONF_USER_TOKEN: ..., CONF_SN: sn})`. Use `data`, not `data_updates`, so that switching to a token removes the old e-mail, country and phone code.
- The options of the entry and its unique id stay untouched. Do not call `_abort_if_unique_id_configured` in these two sources.

### [x] 4. Add the reconfigure and reauthentication menus

- `async_step_reconfigure` shows the menu with `step_id="reconfigure"`.
- `async_step_reauth_confirm` shows the menu with `step_id="reauth_confirm"` instead of the password form. Remove the `{email}` placeholder: an entry created with a token has no e-mail, and reading it today would raise.

### [x] 5. Texts

In `strings.json` and `translations/en.json`, and translated in `translations/pt-BR.json`:

- `config.step.user`, `reconfigure` and `reauth_confirm`: title, description and `menu_options.password` / `menu_options.token`.
- `config.step.password`: the current texts of the `user` step.
- `config.step.token`: title, description (for advanced users who already have a session; the three values belong to the same session) and the three field labels.
- `config.error`: add `invalid_token`, `invalid_host`, `wrong_account`.
- `config.abort`: add `reconfigure_successful`.

### [x] 6. Tests

In `tests/test_config_flow.py` cover:

- The three entry points show the menu.
- Password in the user source creates the entry with the same data as today.
- Token in the user source creates an entry without e-mail, country and phone code.
- A rejected token shows `invalid_token` and never reaches the serial number step.
- A host outside `cloudedge360.com` shows `invalid_host` and makes no cloud call.
- Reconfigure with another account that sees the doorbell replaces the session; switching to a token drops the e-mail keys.
- Reconfigure with an account that lists other devices shows `wrong_account` and leaves the entry unchanged.
- Reauthentication of a token entry (no e-mail) works with both options.

### [x] 7. Documentation and version

- `README.md`, section "Sign in": how to change the account (**Reconfigure**), and the session token option with its three values. State that the token grants full access to the account and must not be shared.
- `ARCHITECTURE.md`, "Sign-in and token" flow: the menu, the token path, reconfigure and the doorbell check.
- `CHANGELOG.md`: `0.11.0`, with "Added" (reconfigure, session token) and "Changed" (setup and reauthentication start with a menu; reauthentication checks that the account can see the doorbell). Also "Fixed": error messages from reading the device no longer include the request details.
- `manifest.json`: `"version": "0.11.0"`.

### [x] 8. Validate

- Run the Validation Commands.

## Execution Notes

- Implemented on 2026-12-30. `async_set_dp` had the same error message leak as `async_get_shadow`, so task 1 covered both.
- `empty` or malformed user ID and token values (spaces, non-ASCII) show `invalid_token`.
- Validation: 132 tests pass; the three text files have the same keys; the flows were driven through the Home Assistant flow manager with a fake cloud.
- Against the real cloud (reads only, saved session): push settings, device list and device state work, a made-up session is rejected with code 1023, and `DEFAULT_API_HOST` matches the saved server.
- Not done: the `Validate` workflow (needs a push) and the manual check in the Home Assistant interface.
- After the code review: the token is probed on reconfigure and reauthentication too, 15 tests were added (147 pass), and two texts were fixed. See codereview.md.

## Validation Commands

- `python -m unittest discover -s tests -t .` (in an environment with Home Assistant installed): all existing and new tests pass.
- `python -c "import json,pathlib; r=pathlib.Path('custom_components/intelbras_allo'); k=lambda d,p='': set().union(*(k(v,p+x+'.') for x,v in d.items())) if isinstance(d,dict) else {p}; a=[k(json.loads((r/f).read_text(encoding='utf-8'))) for f in ('strings.json','translations/en.json','translations/pt-BR.json')]; assert a[0]==a[1]==a[2]"`: the three text files have the same keys.
- The `Validate` workflow (hassfest and HACS) passes after the push.
- Manual, on a real Home Assistant: **Reconfigure** appears in the entry menu; signing in again keeps the entities and options; the camera and sensors recover after the reload. Do not press the gate button.

## Notes

- Setup gains one click (the menu). This is the price of making the token optional while keeping one form per method.
- Not verified: the error the cloud returns for a wrong user ID with a valid token, for a serial number that belongs to another account, or for a token used on the wrong regional server. The checks above fail closed in all three cases, but the message shown may be `cannot_read_device` instead of `invalid_token`.
- Not verified: whether two clients can use the same token at the same time.
- Not verified: that `DEFAULT_API_HOST` is the right region for every account; this is why the server field is editable.
- Signing in with a password during reconfigure may invalidate the token in use (one session per account). If the doorbell check then fails, Home Assistant asks for reauthentication.
- The entry data schema keeps version 1: no migration is needed.
