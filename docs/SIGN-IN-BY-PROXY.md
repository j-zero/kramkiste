# Sign-in by proxy

Kramkiste has its own users and passwords. If a proxy in front of it already signs people in
(Cloudflare Access, Authelia, authentik, oauth2-proxy …), Kramkiste can take the user from there:
whoever passed the proxy is signed in, without a second password.

- [How it works](#how-it-works)
- [Cloudflare Tunnel and Cloudflare Access](#cloudflare-tunnel-and-cloudflare-access)
- [Authelia](#authelia)
- [authentik](#authentik)
- [oauth2-proxy](#oauth2-proxy)
- [Users](#users)
- [Android app and API](#android-app-and-api)
- [Troubleshooting](#troubleshooting)

## How it works

There are two ways.

**Cloudflare Access** puts a token signed by Cloudflare into every request (header
`Cf-Access-Jwt-Assertion`, cookie `CF_Authorization`). Kramkiste checks it against the public keys of
your Cloudflare team: signature, audience (your Access application), issuer (your team) and time.
The e-mail in the token is the user. A forged header does not get in, even if someone reaches
Kramkiste past Cloudflare.

**Any other proxy** writes the user into a header, e.g. `Remote-User: anna`. Kramkiste believes this
header as it comes. That is safe only if

1. the proxy sets (overwrites) the header on every request, so a visitor cannot send their own, and
2. nobody can reach Kramkiste past the proxy.

For the second point keep the container on `127.0.0.1` (`BIND=127.0.0.1`, the default) or, better,
add a shared secret: with `AUTH_PROXY_SECRET` set, the header only counts when the request also
carries `X-Proxy-Secret` with that value, which only your proxy knows.

The password sign-in keeps working in both cases, for example for a request that does not come
through the proxy.

All settings go into `.env` (Compose) or the environment file of the Quadlet service:

| Variable | Meaning |
|---|---|
| `CF_ACCESS_TEAM` | Cloudflare Zero Trust team name (`myteam`) or team domain (`myteam.cloudflareaccess.com`). |
| `CF_ACCESS_AUD` | Application Audience (AUD) tag of the Access application. Both are needed for Cloudflare. |
| `AUTH_HEADER` | Other proxies: the header with the user name or e-mail, e.g. `Remote-User`. |
| `AUTH_PROXY_SECRET` | Optional: the proxy must also send `X-Proxy-Secret` with this value. Use a long random text (`openssl rand -hex 32`). |
| `AUTH_CREATE_USERS` | `1`: create users the proxy signs in that Kramkiste does not know yet. |
| `AUTH_LOGOUT_URL` | Where *Sign out* leads for users signed in by the proxy. Cloudflare: `/cdn-cgi/access/logout` without setting it. |

After changing them, recreate the container (`podman compose up -d`, or restart the service).

## Cloudflare Tunnel and Cloudflare Access

With a tunnel, Kramkiste needs no open port and no certificate of its own: `cloudflared` connects
out to Cloudflare, Cloudflare serves HTTPS and asks for the sign-in. Menu names in the Cloudflare
dashboard change from time to time; the steps stay the same.

**1. Tunnel.** In Cloudflare Zero Trust create a tunnel (*Networks › Tunnels*), install `cloudflared`
on the server as shown there, and add a public hostname:

- hostname: `kramkiste.example.org`
- service: `http://localhost:8000` (the port Kramkiste is published on; keep `BIND=127.0.0.1`)

**2. Access application.** Under *Access › Applications* add a *self-hosted* application for
`kramkiste.example.org` with a policy that allows the people who may use it, e.g. *Emails* with your
family's addresses, and a sign-in method (one-time PIN by e-mail, Google, GitHub …).

**3. AUD tag and team.** Open the application: its overview shows the *Application Audience (AUD)
Tag*, a long hex string. The team domain (`myteam.cloudflareaccess.com`) is in the Zero Trust
settings.

**4. Bypass for the app and the API.** Add a second self-hosted application for the same hostname
with the paths `instance.json` and `api`, and a policy with the action **Bypass** for *Everyone*.
The Android app reads `/instance.json` before anyone signs in, and programs that use access keys call
`/api/v1`; both have their own protection (the instance ID is public anyway, the API needs a key).

**5. Kramkiste.** In `.env`:

```
CF_ACCESS_TEAM=myteam
CF_ACCESS_AUD=4714c1358e65fe4b408ad6d432a5f878f08194bdb4752441fd56faefa9b2b6f2
BASE_URL=https://kramkiste.example.org
```

Recreate the container. Open `https://kramkiste.example.org`: Cloudflare asks you to sign in, then
Kramkiste opens. If your e-mail is not known yet, Kramkiste says so; see [Users](#users).

Kramkiste fetches the public keys from `https://myteam.cloudflareaccess.com/cdn-cgi/access/certs`
and keeps them for an hour (Cloudflare rotates them now and then; an unknown key is fetched at once).
The server needs to reach that address.

## Authelia

Authelia answers the proxy's question "who is this?" and sends the user as `Remote-User` (and the
e-mail as `Remote-Email`). Take one of them:

```
AUTH_HEADER=Remote-User
AUTH_PROXY_SECRET=<long random text>
```

**nginx.** Use the `auth_request` setup from the
[Authelia nginx guide](https://www.authelia.com/integration/proxies/nginx/) and, in the
`location` of Kramkiste, pass the user and the secret on:

```nginx
location / {
    auth_request /internal/authelia/authz;
    auth_request_set $user $upstream_http_remote_user;
    auth_request_set $redirection_url $upstream_http_location;
    error_page 401 =302 $redirection_url;

    proxy_set_header Remote-User $user;                 # always set: a visitor's own header is replaced
    proxy_set_header X-Proxy-Secret "<long random text>";

    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 20m;
    proxy_read_timeout 120s;
}
```

**Caddy.** See the [Authelia Caddy guide](https://www.authelia.com/integration/proxies/caddy/):

```
kramkiste.example.org {
    forward_auth authelia:9091 {
        uri /api/authz/forward-auth
        copy_headers Remote-User Remote-Email
    }
    reverse_proxy 127.0.0.1:8000 {
        header_up X-Proxy-Secret "<long random text>"
    }
    request_body {
        max_size 20MB
    }
}
```

Exempt `/instance.json` and `/api/*` from the sign-in (Authelia: an access control rule with
`policy: bypass` for these resources) if you use the Android app or the API; see
[Android app and API](#android-app-and-api).

## authentik

Create a *Proxy Provider* in *Forward auth (single application)* mode for
`https://kramkiste.example.org`, an application that uses it, and add it to your outpost. authentik
sends `X-authentik-username` and `X-authentik-email`:

```
AUTH_HEADER=X-authentik-email
AUTH_PROXY_SECRET=<long random text>
```

Take the nginx or Caddy snippet from the provider's *Setup* tab in authentik (or the
[authentik docs](https://docs.goauthentik.io/docs/add-secure-apps/providers/proxy/server_nginx)), make
sure the e-mail header is passed on to Kramkiste, and add the secret:

```nginx
auth_request_set $authentik_email $upstream_http_x_authentik_email;
proxy_set_header X-authentik-email $authentik_email;
proxy_set_header X-Proxy-Secret "<long random text>";
```

In authentik, *Unauthenticated Paths* of the provider can exempt `^/instance\.json$` and `^/api/.*`.

## oauth2-proxy

oauth2-proxy can sit in front of Kramkiste as the proxy itself
(`--upstream=http://127.0.0.1:8000`). With `--pass-user-headers` (the default) it sends
`X-Forwarded-User` and `X-Forwarded-Email`:

```
AUTH_HEADER=X-Forwarded-Email
```

Bind oauth2-proxy to the public side and Kramkiste to `127.0.0.1`, so all requests go through it.
`--skip-auth-route` exempts paths, e.g. `--skip-auth-route='^/instance\.json$' --skip-auth-route='^/api/'`.

## Users

The proxy gives a name or an e-mail. The Kramkiste user is the one whose **login name** or
**proxy login** equals it (upper and lower case do not matter).

- **Existing users:** as administrator, open *Settings*. With sign-in by proxy switched on, every
  user has a field *Proxy login*: enter the e-mail they sign in with at the proxy. Their collections,
  favourites and settings stay as they are.
- **New users:** with `AUTH_CREATE_USERS=1`, an unknown user is created at their first visit: the
  login name is the part of the e-mail before `@`, the proxy login is the e-mail. They are not
  administrators, except the very first user of an empty installation. Without it, an unknown user
  sees a note that an administrator has to enter them first.
- Users created this way have a random password. An administrator can set one under *Settings* if
  they also want to sign in without the proxy.

*Settings* shows the administrator which sign-in is active and as whom the proxy signed in the
current request; that is the quickest check after setting it up.

## Android app and API

- The Android app first reads `/instance.json` from the server, and other programs (Home Assistant,
  scripts) call `/api/v1` with an access key. A proxy that asks for a sign-in stops both, so exempt
  these two paths, as shown for each proxy above.
- Inside the app, Kramkiste runs in a web view: the proxy's sign-in page shows there like in a
  browser. Not every sign-in method works in a web view (Google, for example, refuses embedded
  browsers); e-mail codes and username/password do.

## Troubleshooting

**"The proxy in front signed you in as …, but no user of Kramkiste belongs to it."** The sign-in
works; enter that value as proxy login of a user, or set `AUTH_CREATE_USERS=1`.

**Kramkiste shows its own sign-in page.** The request came without a usable proxy login:

- Cloudflare: are `CF_ACCESS_TEAM` and `CF_ACCESS_AUD` exactly as in the dashboard (the AUD tag of
  *this* application)? Can the server reach `https://<team>.cloudflareaccess.com`? Failures to fetch
  the keys are written to `data/kramkiste.log`.
- Other proxies: does the header reach Kramkiste under the name in `AUTH_HEADER`? With
  `AUTH_PROXY_SECRET`, does the proxy send `X-Proxy-Secret` with exactly that value?

**Sign out does nothing.** A user signed in by the proxy is signed in again on the next request.
Sign out at the proxy: Cloudflare does that by itself (`/cdn-cgi/access/logout`); for other proxies set
`AUTH_LOGOUT_URL`, e.g. `https://auth.example.org/logout`.
