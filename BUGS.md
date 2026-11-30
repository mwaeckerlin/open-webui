# Bugs

Every defect found in a released version, with the regression test that pins its fix in [TESTS.md](TESTS.md).

- **B1 — `start.py --reindex` fails without the trusted header (found after 1.0.3, fixed in 1.0.4).** The reindex of the upgrade signed in through `WEBUI_AUTH_TRUSTED_EMAIL_HEADER`, so a deployment that signs in through OpenID Connect alone, with `ENABLE_PASSWORD_AUTH=false`, `ENABLE_LOGIN_FORM=false` and no trusted header, could not run it. The command now makes the session token of the administrator in its own process with `create_token` of Open WebUI, and its refusals of an unknown address and of a role user stay. Tests: `tests/unit/test_start.py` › Reindex (the token function, no sign-in mode, no token for a role user or an unknown address, an inactive administrator), `tests/run-e2e.sh` › reindex_without_trusted_header_and_sign_in_modes_embeds_every_file_again.
