# Using the clinic assistant from another computer on the clinic network

For staff (front desk, nurses, clinicians, admins) who open the app from their own PC rather than
on the Spark itself. Synthetic-data pilot: **never type real patient details**, on any screen.

## The address

**https://10.170.1.132:28443/**

- Use `https://` and port `28443`. If you type `http://10.170.1.132:28443/` you are sent to the
  `https://` address automatically.
- On the Spark itself, `http://127.0.0.1:28000/` keeps working exactly as before.
- Only the web app is on the clinic network. The database, the AI models and every other part of
  the system stay on the Spark and cannot be reached from your PC.

## First visit: accepting the certificate

The Spark uses its own certificate, made by the clinic, not one bought from a public authority. The
first time, your browser warns you. There are two ways; the first is better.

### Option 1 (recommended): install the clinic certificate once

Ask the administrator for the file **`ca.crt`**. They copy it from `.local/gateway-tls/ca.crt` on
the Spark (a USB stick or a shared folder is fine; it is not secret).

1. Before installing it, compare its **SHA-256 fingerprint** with the one the administrator reads
   out to you (printed when the certificate was made). If they differ, stop and tell the
   administrator.
2. Install it:
   - **Windows (Edge or Chrome):** double-click `ca.crt` → *Install Certificate* → *Current User*
     → *Place all certificates in the following store* → *Trusted Root Certification
     Authorities* → *Finish*.
   - **macOS:** double-click `ca.crt` (Keychain Access opens) → find "Clinic Assistant local CA"
     → *Trust* → *When using this certificate: Always Trust*.
   - **Firefox (any system):** Settings → Privacy & Security → Certificates → *View
     Certificates* → *Authorities* → *Import* → tick *Trust this CA to identify websites*.
3. Close and reopen the browser, then open the address. There is no warning now.

### Option 2: accept the warning for this site only

On the warning page choose *Advanced* → *Continue to 10.170.1.132 (unsafe)* (Chrome/Edge) or
*Accept the risk and continue* (Firefox). Do this only on the clinic network and only for
`10.170.1.132:28443`. Some browsers ask again after a restart.

**Never accept a certificate warning for any other address.**

## Getting an account

Accounts are personal: never share one. The administrator creates yours on the Spark:

```
uv run python -m scripts.db.add_staff --username NAME --role front_desk|nurse|clinician|admin \
    --display-name "Full name" --requested-by "who asked"
```

You type your own password twice, hidden, at the administrator's terminal: at least 12
characters, not your username or name. Nobody sends a password by chat, email or SMS. A
forgotten password is reset the same way (`scripts.db.reset_password`, ADR 0037).

## Signing in

- After **5 wrong passwords in 15 minutes** the username is locked for up to 15 minutes. The
  page says so. Wait, or ask the administrator to reset your password (that also unlocks it).
- Sign-in attempts from the clinic network are also rate-limited per PC.
- Sign out when you leave the PC (*Sign out*, top right). Your session is kept only in that browser
  tab.

## The voice call page (/call)

The microphone works only on the `https://` address. The first time, the browser asks to use the
microphone: allow it for `10.170.1.132:28443` only.

## If it does not work

| What you see | What to do |
|---|---|
| "This site can't be reached" | You are not on the clinic network, or the LAN access is not switched on. Tell the administrator. |
| A certificate warning after installing `ca.crt` | The certificate was renewed. Get the new `ca.crt`. |
| "Too many failed sign-ins" | Wait 15 minutes, or ask for a password reset. |
| The front desk paths are needed and the app is down | Web booking, the phone keypad menu, transfer to a person and the callback queue keep working without the AI. Phone the front desk. |

## For the administrator: switching LAN access on and off

Read ADR 0039 §4 first. Once, on the Spark, from the repository root:

```
scripts/gateway/make_lan_cert.sh
```

This writes the certificate and key to `.local/gateway-tls/` and the local CA to `.local/lan-ca/`.
Both folders are gitignored and never committed. Check the new configuration in a throwaway
container, then restart only the gateway with the LAN override:

```
docker run --rm --network none \
  -v "$PWD/deploy/gateway/nginx.conf:/etc/nginx/nginx.conf:ro" \
  -v "$PWD/deploy/gateway/lan-tls.conf:/etc/nginx/clinic.d/lan-tls.conf:ro" \
  -v "$PWD/.local/gateway-tls:/etc/nginx/lan-tls:ro" \
  --add-host clinic-backend:127.0.0.1 --add-host clinic-voice:127.0.0.1 \
  --add-host clinic-postgres:127.0.0.1 --add-host clinic-valkey:127.0.0.1 \
  nginx:1.28.0-alpine@sha256:30f1c0d78e0ad60901648be663a710bdadf19e4c10ac6782c235200619158284 nginx -t
docker compose -f deploy/compose.yaml -f deploy/compose.lan.yaml up -d --no-deps gateway
```

To switch it off again: `docker compose -f deploy/compose.yaml up -d --no-deps gateway`.
