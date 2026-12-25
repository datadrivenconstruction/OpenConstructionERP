# Two-factor sign-in and passkeys

A second factor protects a password sign-in: a code from an authenticator app, or a passkey on your device or security key. A passkey replaces typing the code, not the password. Single sign-on uses your identity provider instead.

## Turn it on

Open **Settings**, tab **Account**, card **Two-factor authentication**.

1. **Authenticator app.** Press **Set up authenticator app**, add the key to the app, enter the 6-digit code and press **Turn on**.
2. **Passkey.** Press **Add a passkey**, confirm your password (and your second factor, if you already have one), give it a name and press **Create the passkey**. You can keep up to 10. An authenticator app is not required first.
3. **Recovery codes** are shown when you set up your first factor. There are 10, each works once, and they are not shown again. Store them away from your phone and computer.

## Sign in

After the password, enter the code from the app or a recovery code, or press **Use a passkey**. After 5 wrong codes the second factor is locked for 15 minutes.

## Change or remove

Removing a passkey or turning the authenticator off needs your password plus a code or passkey. **New recovery codes** replaces all old ones and needs your password plus an authenticator code or passkey; a recovery code is not accepted there. Removing your last factor also discards the recovery codes.

## For administrators

**Require it for roles.** **Settings**, tab **Identity**, **Require two-factor authentication**: tick the roles. People of those roles without a second factor set up an authenticator app at their next sign-in. The environment variable `MFA_REQUIRED_ROLES` (for example `admin,manager`) sets the starting value; the saved choice wins.

**Address passkeys are bound to.** A passkey only works on the address it was created for. Set both variables to the public host that people type in the browser:

```
WEBAUTHN_RP_ID=erp.example.com
WEBAUTHN_ORIGINS=https://erp.example.com
```

- `WEBAUTHN_RP_ID` is the domain only: no scheme, no port.
- `WEBAUTHN_ORIGINS` lists exact origins, comma separated, with scheme and any port.
- Both must match the public host. The host of every origin must be the RP ID or a subdomain of it.
- Set them behind a reverse proxy that rewrites the Host header. If they are empty, the platform takes them from the address of the request.
- `docker-compose.prod.yml` and `docker-compose.quickstart.yml` pass both through to the backend. With another setup, pass them yourself.
- Browsers offer passkeys only over HTTPS (or on `localhost`), and never on an IP address. The desktop app runs on `127.0.0.1`, so it offers the authenticator app only.

**Changing the RP ID later makes every saved passkey unusable.** Choose the final domain before people enrol. If you must change it, tell users to sign in with their authenticator app or a recovery code and add a new passkey.

**Lost access.** A user with a lost phone uses a recovery code. If those are gone too, an administrator clears the user's second factor with `POST /api/v1/users/{user_id}/mfa/reset/`; there is no button for this yet. The reset removes the authenticator, the passkeys and the recovery codes, so confirm the person's identity first.
