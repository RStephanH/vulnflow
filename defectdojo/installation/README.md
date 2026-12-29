# DefectDojo: Installation (POC)

Deploys [DefectDojo](https://github.com/DefectDojo/django-DefectDojo) with Docker Compose as one of the VulnFlow building blocks. DefectDojo is the central place where findings from every scanner (Nessus, Trivy, ...) are imported, deduplicated and tracked.

The web interface is served **over HTTPS only**, with a **self-signed certificate that we generate ourselves**, on the **network address you choose** (`DD_BIND_IP`): `127.0.0.1` for this machine only, or the IP of a network interface to make it reachable from that network. The goal of the certificate is to **encrypt the traffic**.

This is a **proof of concept** setup, not a hardened production deployment. See [Known limitations](#known-limitations).

> **Throughout this document, "installation directory" means the directory that contains `upstream/`, `ssl/` and `docker-compose.local.yml`.** Commands are always given relative to it, or to `upstream/` inside it.

## Layout

```
<installation dir>/
├── README.md                  # this file
├── docker-compose.local.yml   # our override: own certificate, HTTPS only, bind address
├── .env.example               # template, copy to .env (git-ignored)
├── ssl/                       # our certificate and private key (git-ignored)
│   ├── nginx.crt              #   NEXT TO upstream/, not inside it
│   └── nginx.key
└── upstream/                  # pinned clone of the official repo (git-ignored)
```

`ssl/` sits **next to** `upstream/`, not inside it. Compose resolves the paths of our override from `upstream/`, so it looks for `../ssl/nginx.crt`.

We do **not** edit any upstream file. HTTPS comes from upstream's own `docker-compose.override.https.yml`, which we pass explicitly with `-f` (upstream's documented way is a symlink named `docker-compose.override.yml`, which would modify the clone). Our changes live in `docker-compose.local.yml`, so the clone can be upgraded by re-cloning a newer tag.

## What gets started

| Service | Role |
| --- | --- |
| `nginx` | Web entry point (HTTPS), the only service with a published port |
| `uwsgi` | The DefectDojo application |
| `celeryworker` | Background jobs (large imports, deduplication) |
| `celerybeat` | Scheduler for periodic jobs |
| `valkey` | Message broker and cache |
| `postgres` | Database |
| `initializer` | Runs once: prepares the database and creates the `admin` user |

## Prerequisites

- Docker Engine with the Compose plugin, **Compose >= 2.24** (check: `docker compose version`)
- `git` and `openssl`
- Port `8443` free on the address you choose (check: `ss -tlnp | grep ':8443\b'`)

## 1. Clone upstream at a pinned version

```bash
cd <installation dir>

# List the latest release tags and pick one
git ls-remote --tags --refs https://github.com/DefectDojo/django-DefectDojo \
  | sed 's#.*/##' | sort -V | tail -5

export DOJO_VERSION=<tag-you-picked>
git clone --depth 1 --branch "$DOJO_VERSION" \
  https://github.com/DefectDojo/django-DefectDojo upstream

# The HTTPS override must exist in the version you picked
ls upstream/docker-compose.override.https.yml
```

Pinning a tag makes the deployment reproducible. Write the version you used in the table at the bottom of this file.

## 2. Configure secrets, address and certificate

### 2.1 Environment file

The upstream compose file ships **public default values** for `DD_SECRET_KEY` and `DD_CREDENTIAL_AES_256_KEY`. Anyone can read them on GitHub, so always override them. Do this **before the first start**: the AES key encrypts stored credentials, and changing it later can make existing data unreadable.

```bash
cp .env.example .env
chmod 600 .env

sed -i "s|^DD_SECRET_KEY=.*|DD_SECRET_KEY=$(openssl rand -hex 32)|" .env
sed -i "s|^DD_CREDENTIAL_AES_256_KEY=.*|DD_CREDENTIAL_AES_256_KEY=$(openssl rand -hex 16)|" .env
sed -i "s|^DJANGO_VERSION=.*|DJANGO_VERSION=${DOJO_VERSION}|" .env
sed -i "s|^NGINX_VERSION=.*|NGINX_VERSION=${DOJO_VERSION}|" .env
```

> The image tags on Docker Hub should match the git tag. If `pull` fails with "manifest unknown", check the available tags on Docker Hub and adjust `DJANGO_VERSION` / `NGINX_VERSION` in `.env`.

### 2.2 Choose the address DefectDojo listens on

`DD_BIND_IP` decides **who can reach DefectDojo**:

| Value | Reachable from |
| --- | --- |
| `127.0.0.1` (default) | This machine only. Use an SSH tunnel for remote access (step 6) |
| IP of a network interface | Every machine that can reach that network |
| `0.0.0.0` | Every interface, **including public ones. Avoid.** |

List the addresses of the machine and pick the one of the **internal** network:

```bash
ip -4 -br addr
```

Then record it, using a **fixed** address (a DHCP lease that changes will break the certificate, see below):

```bash
sed -i "s|^DD_BIND_IP=.*|DD_BIND_IP=<the-ip-you-picked>|" .env
```

Before choosing a network address, read [Exposing DefectDojo on a network](#exposing-defectdojo-on-a-network).

### 2.3 TLS certificate (self-signed)

Upstream can generate a certificate itself, but its script (`entrypoint-nginx.sh`) does so at **every start** of the nginx container, with the name `CN=nginx` and no subject alternative names. The certificate therefore changes on each restart, and a client that checks the server name would reject it. We create our own instead, with the names we actually use, valid for one year.

**The certificate must list every address or name used to reach DefectDojo**, otherwise clients that check the name reject it. From the installation directory:

```bash
mkdir -p ssl

BIND_IP=$(grep '^DD_BIND_IP=' .env | cut -d= -f2)

openssl req -x509 -subj '/CN=localhost' -nodes -newkey rsa:4096 \
  -keyout ssl/nginx.key -out ssl/nginx.crt -days 365 \
  -addext "subjectAltName = DNS:localhost, IP:127.0.0.1, IP:::1, IP:${BIND_IP}"

# Check the names it contains
openssl x509 -in ssl/nginx.crt -noout -ext subjectAltName
```

If users will reach DefectDojo through a host name, append it to the list, for example `, DNS:dojo.example.lan`.

The file names matter: `nginx.crt` and `nginx.key` are what the upstream nginx configuration expects (`/etc/nginx/ssl/nginx.crt` and `.key`).

Key permissions are handled in step 3.2, once the image is pulled, because they depend on the user nginx runs as.

### 2.4 `.gitignore`

Make sure these entries are in the repository `.gitignore` **before your first `git add`**. A private key pushed to a public repository must be considered compromised:

```
.env
<path-to-installation-dir>/ssl/
<path-to-installation-dir>/upstream/
```

### 2.5 Access through a host name (optional)

To reach DefectDojo at a name such as `dojo.vulnflow.internal` instead of the IP, four things are needed. In testing, login worked through the IP but failed through the name with "CSRF verification failed".

**1. Resolve the name** on every client machine:

```bash
echo "<bind-ip> dojo.vulnflow.internal" | sudo tee -a /etc/hosts
```

**2. Add the name to the certificate**: append `, DNS:dojo.vulnflow.internal` to `subjectAltName` in step 2.3. If the certificate already exists, regenerate it (see [Renewing the certificate](#renewing-the-certificate-or-adding-an-address)).

**3. Declare the origin** in `.env` (scheme, host and port, no trailing slash):

```
DD_CSRF_TRUSTED_ORIGINS=https://dojo.vulnflow.internal:8443
```

**4. Pass it to the application**: `.env` alone is not enough. In `docker-compose.local.yml`, add this under the existing `services:` key:

```yaml
  uwsgi:
    environment:
      DD_CSRF_TRUSTED_ORIGINS: "${DD_CSRF_TRUSTED_ORIGINS:-}"
```

If the stack is already running, apply with `dc up -d`, then `dc restart nginx`.

## 3. Start

All commands run from `<installation dir>/upstream`. A small shell function avoids retyping the long compose command:

```bash
cd upstream

dc() {
  docker compose -p defectdojo \
    --env-file ../.env \
    -f docker-compose.yml \
    -f docker-compose.override.https.yml \
    -f ../docker-compose.local.yml "$@"
}
```

(Redefine `dc` in every new terminal. The order of the `-f` files matters: the last one wins.)

### 3.1 Check what Compose understood, before starting anything

```bash
dc config | grep -B1 -A6 "ports:"            # ONE published port: 8443, host_ip = your DD_BIND_IP
dc config | grep GENERATE_TLS_CERTIFICATE    # must be "false"
dc config | grep -B1 -A4 "nginx.crt"         # our certificate is bind-mounted, read-only
```

### 3.2 Pull the images and give nginx access to the key

```bash
dc pull
```

The private key is a file on your machine. The nginx container runs as a different user and must be allowed to read it. Linux decides with three categories: the file's **owner**, the file's **group**, and **everyone else**. Find out who nginx is:

```bash
docker run --rm --entrypoint id \
  "defectdojo/defectdojo-nginx:$(grep '^NGINX_VERSION=' ../.env | cut -d= -f2)"
```

Observed with upstream tag `3.5.400`: `uid=1001 gid=0(root) groups=0(root)`. The user is 1001, but its **group is 0**, not 1001. Your key is owned by you with mode `600`, so nginx falls in "everyone else" and gets `Permission denied`.

Give the key to **the group nginx belongs to** (here `0`) and let that group read it:

```bash
cd ..                                  # the installation directory
sudo chgrp 0 ssl/nginx.key             # use the gid printed by the `id` command above
chmod 640 ssl/nginx.key
ls -ln ssl/nginx.key                   # expected: -rw-r----- <your uid> 0 ... nginx.key
cd upstream
```

On a single-user machine, group `0` (`root`) has no regular members, so this is safe. On a shared server, prefer an ACL that grants read access to the container's **uid** only (needs the `acl` package):

```bash
chmod 600 ssl/nginx.key
sudo setfacl -m u:<uid>:r ssl/nginx.key       # the uid printed by the `id` command
getfacl ssl/nginx.key                          # must contain: user:<uid>:r--
```

Do not combine the two methods: a `chmod` applied after an ACL changes the ACL mask and can silently cancel it. If your Docker runs in rootless mode, user numbers are shifted between the host and the container and neither method applies as written.

### 3.3 Start

```bash
dc up -d
dc logs -f initializer      # Ctrl+C to leave the logs
```

The first start takes several minutes: the `initializer` builds the database before the other services start.

## 4. Verify

Replace `<bind-ip>` with your `DD_BIND_IP`:

```bash
dc ps                                           # all services Up; initializer Exited (0)
ss -tlnp | grep -E ':(8080|8443)\b'             # ONLY <bind-ip>:8443, nothing on 8080
dc logs --tail=20 nginx                         # no [emerg] line
curl -sI --cacert ../ssl/nginx.crt https://<bind-ip>:8443/ | head -1
```

The last command validates the certificate against our own file, **without** `-k`. A successful HTTP status line means the connection is encrypted and that the server presented exactly the certificate we created.

Check that nginx really serves **our** certificate and not another one. Both fingerprints must be identical:

```bash
openssl x509 -in ../ssl/nginx.crt -noout -fingerprint -sha256

openssl s_client -connect <bind-ip>:8443 -servername <bind-ip> </dev/null 2>/dev/null \
  | openssl x509 -noout -fingerprint -sha256
```

Plain HTTP is not published, so this must fail with "connection refused":

```bash
curl -sI http://<bind-ip>:8080
```

If `DD_BIND_IP` is a network address, also test **from another machine** on that network (copy only `ssl/nginx.crt`, never the key):

```bash
curl -sI --cacert nginx.crt https://<bind-ip>:8443/ | head -1
```

## 5. First login

The `admin` password is generated once and printed in the initializer logs:

```bash
dc logs initializer | grep "Admin password:"
```

Store it in a password manager right away (never in Git). Open `https://<bind-ip>:8443`. The browser warns because the certificate is not signed by a known authority (see [About the certificate](#about-the-certificate)): accept it for this POC, or import `ssl/nginx.crt` into the browser. Log in as `admin`.

Lost the password? Reset it:

```bash
dc exec -it uwsgi ./manage.py changepassword admin
```

## 6. Access from another machine

**If `DD_BIND_IP` is a network address:** browse directly to `https://<bind-ip>:8443` from any machine that can reach that network.

**If `DD_BIND_IP` is `127.0.0.1`:** the port is only reachable from the server itself. Open an SSH tunnel from your laptop:

```bash
ssh -N -L 8443:localhost:8443 user@server
```

Then browse to `https://localhost:8443`. `localhost` in the `-L` argument is resolved **on the server**. Keep the same local port (8443) so the address matches the certificate names.

## Exposing DefectDojo on a network

Binding to a network address makes DefectDojo reachable by every machine of that network. Before doing it:

- **`ufw` does not protect published Docker ports.** Docker writes its own iptables rules ahead of ufw's, so a rule such as `ufw deny 8443` has **no effect** on a published container port. Limit exposure with the choice of the interface (`DD_BIND_IP`), with network segmentation, and, if needed, with rules in Docker's dedicated `DOCKER-USER` chain. The exact rules depend on your firewall stack (iptables, nftables, firewalld): check them on the real host, and verify from a machine that must be **blocked**.
- **Choose an internal interface**, never a public one. Never use `0.0.0.0`.
- **Change the `admin` password right after the first login**, and use a strong one: the login page is now reachable by others.
- **Use a fixed address.** If the interface gets a new IP (DHCP), the port can no longer be published on the old one (Docker reports "cannot assign requested address") and the certificate no longer matches. Use a static address or a DHCP reservation.
- **Only what you publish is exposed.** PostgreSQL and Valkey stay inside the Compose network, unreachable from outside.
- **Optional hardening:** `DD_ALLOWED_HOSTS` defaults to `*`. In `.env` you can restrict it to the names and addresses users really type (comma-separated, for example `<bind-ip>,localhost`). Test the login afterwards: a wrong value makes the application answer "Bad Request (400)".
- **In a company that already has a reverse proxy**, DefectDojo is better reached only through it, and `DD_BIND_IP` can stay on `127.0.0.1` (or on an address reachable only by the proxy).

## About the certificate

- **Purpose: encrypting the traffic.** Anyone sniffing the network sees only encrypted data.
- **No certificate authority vouches for it**, so browsers warn. You can accept the warning, or import `ssl/nginx.crt` into the browser or system trust store of each machine.
- **It must contain the address you use.** Reaching DefectDojo at an address that is not in `subjectAltName` triggers a name mismatch error for any client that verifies the name. Add the address and regenerate (below).
- **Stable on purpose.** Unlike upstream's generated certificate, ours does not change when the container restarts, so clients can trust it once.
- **API clients.** Scripts and tools that call the DefectDojo API (`curl`, Shuffle, a future VulnFlow service) should verify the server against our file instead of disabling verification:

  ```bash
  curl --cacert /path/to/ssl/nginx.crt https://<bind-ip>:8443/api/v2/...
  ```

  `curl -k` (skip verification) works too but removes the protection against an impostor server. Use it only for a quick lab test. A tool running in a container also needs the certificate file mounted, and must reach DefectDojo at an address listed in the certificate.
- **Expiry: 365 days.** Check with `openssl x509 -in ssl/nginx.crt -noout -enddate`.

### Renewing the certificate, or adding an address

From the installation directory:

```bash
BIND_IP=$(grep '^DD_BIND_IP=' .env | cut -d= -f2)
HOST_NAME=dojo.vulnflow.internal   # drop the DNS entry below if you use the IP only

openssl req -x509 -subj '/CN=localhost' -nodes -newkey rsa:4096 \
  -keyout ssl/nginx.key -out ssl/nginx.crt -days 365 \
  -addext "subjectAltName = DNS:localhost, IP:127.0.0.1, IP:::1, IP:${BIND_IP}, DNS:${HOST_NAME}"
```

Re-apply the key permissions from step 3.2 if `ls -ln` shows the group or mode changed, then from `upstream/`: `dc restart nginx`. Distribute the new `nginx.crt` to every client that trusts it.

## Stop and reset

```bash
dc stop                 # pause, keep everything
dc down                 # remove containers, KEEP the data volumes
dc down --volumes       # remove containers AND all data (database, media): irreversible
```

The certificate in `ssl/` is not touched by any of these commands. After changing `DD_BIND_IP`, run `dc up -d` again: Compose recreates the nginx container with the new published address.

## Known limitations

- **Self-signed certificate**: encrypts the traffic, but no authority vouches for the server. In production, use a certificate signed by a real or internal CA, usually through a reverse proxy.
- **Certificate renewal is manual** (one year validity), and the certificate is tied to the addresses listed when it was created.
- **Network exposure is not firewalled by this setup.** Restricting who can connect is up to the network and the host firewall (see above).
- **Database password is the upstream default** (`defectdojo`). PostgreSQL is not published outside the Compose network, so the risk is limited for a POC. If you change it, set **both** `DD_DATABASE_PASSWORD` and `DD_DATABASE_URL` consistently, otherwise the application cannot connect.
- **`DD_ALLOWED_HOSTS` defaults to `*`**, to be restricted in production.
- **Upstream compose is meant for evaluation**, not production, as stated in its own header. See the official [Running in Production](https://docs.defectdojo.com/en/open_source/installation/running-in-production/) guide.
- **Resources are not tuned.** The stack runs seven containers; memory limits are not set.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Browser warns "connection not private" | Expected without a trusted authority, see [About the certificate](#about-the-certificate) |
| Name mismatch error (`curl`: "no alternative certificate subject name matches") | The address you typed is not in the certificate: `openssl x509 -in ssl/nginx.crt -noout -ext subjectAltName`, then regenerate with the address added |
| `bind source path does not exist` on `dc config` / `dc up` | `ssl/nginx.crt` or `ssl/nginx.key` is missing, or `ssl/` is not **next to** `upstream/`: `ls -l ../ssl` from `upstream/` |
| `nginx` fails with `cannot load certificate key ... Permission denied` | The container user cannot read `nginx.key`: step 3.2. Compare the output of `id` (container) with `ls -ln ssl/nginx.key` |
| `nginx` logs mention a bad certificate or key | The two files do not match, or a file is empty: regenerate both together |
| The served fingerprint differs from `ssl/nginx.crt` | `dc config \| grep GENERATE_TLS_CERTIFICATE` must show `false`, and `-f ../docker-compose.local.yml` must be the last `-f` |
| `cannot assign requested address` on `up` | `DD_BIND_IP` is not an address of this machine (typo, interface down, or the address changed) |
| `invalid IP` / `invalid hostIP` on `dc config` | Malformed `DD_BIND_IP` in `.env` |
| Works locally, "connection timed out" or "refused" from another machine | `DD_BIND_IP` is still `127.0.0.1`, or a firewall or network rule blocks 8443; `ss -tlnp \| grep :8443` shows what is really published |
| `port is already allocated` | `ss -tlnp \| grep ':8443\b'`, or set `DD_TLS_PORT` in `.env` |
| Page does not load right after `up` | `dc ps`; wait for the `initializer` to finish |
| `manifest unknown` on pull | Docker Hub tag differs from the git tag, see step 2.1 |
| Port published on `0.0.0.0`, or more than one published port | The `-f ../docker-compose.local.yml` flag is missing or not last, or Compose is older than 2.24 |
| "Bad Request (400)" | `DD_ALLOWED_HOSTS` does not contain the address you typed |
| Login fails with "CSRF verification failed" through a host name | Declare the origin in `.env` **and** in the `uwsgi` environment, see step 2.5 |
| Application cannot reach the database | Inconsistent `DD_DATABASE_PASSWORD` / `DD_DATABASE_URL` |

## Deployed version

| Date | Upstream tag | Bind address | Certificate expiry | Host |
|---|---|---|---|---|
| | | | | |
