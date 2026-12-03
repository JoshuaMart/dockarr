import os

from ..core.http import ApiClient
from ..core.registry import Module


def _origin():
    # Must match the ORIGIN env set on the container in docker-compose.yml.
    domain = os.environ.get("DOCKARR_DOMAIN") or "dockarr.local"
    return f"https://profilarr.{domain}"


def _client(ctx):
    base = ctx.config.service_url("profilarr")
    # Profilarr uses SvelteKit form actions: form-encoded body + the
    # x-sveltekit-action header. Its CSRF check compares Origin against the
    # ORIGIN env, i.e. the external Caddy URL, not the host port we talk to.
    return ApiClient(
        base, headers={"x-sveltekit-action": "true", "Origin": _origin()}
    )


def _keep_session(client):
    # ORIGIN is https, so the session cookie comes back `Secure` and requests
    # would never resend it over the plain-http host port. Re-store it unsecured.
    jar = client.session.cookies
    for cookie in list(jar):
        if cookie.name == "session" and cookie.secure:
            jar.clear(cookie.domain, cookie.path, cookie.name)
            jar.set("session", cookie.value, domain=cookie.domain, path=cookie.path)


def _logged_in(client):
    _keep_session(client)
    return "session" in client.session.cookies.get_dict()


def _login(client, username, password):
    client.session.cookies.clear()
    client.post("/auth/login", data={"username": username, "password": password})
    return _logged_in(client)


class Profilarr(Module):
    name = "profilarr"
    depends = ()

    def is_done(self, ctx):
        creds = ctx.secrets.get("profilarr")
        if not creds:
            return False
        client = _client(ctx)
        try:
            client.wait_until_up("/api/v1/health", timeout=10)
        except TimeoutError:
            return False
        return _login(client, creds["username"], creds["password"])

    def run(self, ctx):
        client = _client(ctx)
        client.wait_until_up("/api/v1/health")

        username, password = ctx.secrets.create("profilarr")
        client.session.cookies.clear()
        client.post(
            "/auth/setup",
            data={
                "username": username,
                "password": password,
                "confirmPassword": password,
            },
        )
        # Success sets a `session` cookie. If setup didn't auto-login, a fresh
        # login with the new credentials confirms the account was created.
        if _logged_in(client) or _login(client, username, password):
            ctx.log.info(f"  account '{username}' created")
            return
        raise RuntimeError(
            "profilarr setup failed or already provisioned with unknown "
            "credentials — run 'make reset' to start clean"
        )


MODULE = Profilarr()
