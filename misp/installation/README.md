# MISP: Installation (POC)

Deploys [MISP](https://github.com/MISP/MISP) with Docker Compose as one of the VulnFlow building blocks. MISP is the threat-intelligence platform: it stores indicators of compromise (IPs, domains, hashes), correlates them across events, and shares them with other tools (Wazuh, Shuffle) through its API.

This is a **proof of concept** setup, not a hardened production deployment. See [Known limitations](#known-limitations).

## Layout

```
misp/installation/
├── README.md                  # this file
├── docker-compose.local.yml   # our override: ports bound to 127.0.0.1
├── .env                       # generated from upstream/template.env (git-ignored)
└── upstream/                  # clone of the official repo (git-ignored)
```

We do **not** edit the upstream `docker-compose.yml`. Our changes live in `docker-compose.local.yml`, so the upstream clone stays clean and can be upgraded by pulling a newer commit.

## What gets started

Service names below follow the upstream documentation. Confirm them on your clone with `dc config --services` (see step 3).

| Service | Role |
|---|---|
| `misp-nginx` | Web entry point (TLS, reverse proxy to PHP-FPM), the only service with published ports |
| `misp-core` | The MISP application (PHP), background workers and scheduled tasks |
| `misp-modules` | Enrichment, import and export modules (Python) |
| `db` | MariaDB database (events, attributes, users) |
| `redis` | Cache, sessions and background-job queues |
| `mail` | Local mail relay (Exim4) for notifications |
| `misp-guard` | Optional (compose profile), sharing-policy filter. **Not enabled here** |

## Prerequisites

- Docker Engine **25+** with the Compose plugin, **Compose >= 2.24** (check: `docker -v` and `docker compose version`). Upstream asks for Compose 2.17+, our override uses the `!override` tag which needs 2.24
- `git` and `openssl`
- Access to `ghcr.io` and Docker Hub (images and base images are pulled from both)
- Free ports `9080` and `9443` on localhost (check: `ss -tlnp | grep -E ':(9080|9443)\b'`)
- At least **8 GB of RAM available** for MISP alone (4 GB is the practical floor, see [Low-memory tuning](#low-memory-tuning))

> Port choice: upstream defaults to 80/443. In this stack DefectDojo already uses `8080`/`8443`, and other tools (Wazuh dashboard, GLPI) may use 443 and 80 on the same host, so MISP uses `9080`/`9443`.

## 1. Clone upstream and record the version

Upstream does not publish git tags: images are tagged when pushed to the registry. We therefore pin by **commit** and by **image tags** (`CORE_TAG`, `MODULES_TAG` in `.env`).

```bash
cd misp/installation

git clone --depth 1 https://github.com/MISP/misp-docker upstream
git -C upstream log -1 --format='%h %cs'     # note this commit in the table at the bottom
```

To reproduce a deployment later, clone, then `git checkout <commit>`.

## 2. Configure secrets and TLS

### 2.1 Environment file

`.env` is read by Compose (`--env-file`). Start from the upstream template so that every variable exists, then override the ones that matter.

```bash
cp upstream/template.env .env
chmod 600 .env

# set a variable in .env:
#   1. replace the active line if there is one,
#   2. else uncomment the template's commented line (e.g. "# NGINX_HTTP_PORT=80"),
#   3. else append the variable at the end of the file.
setenv() {
  if grep -q "^$1=" .env; then
    sed -i "s|^$1=.*|$1=$2|" .env
  elif grep -q "^#[[:space:]]*$1=" .env; then
    sed -i "0,/^#[[:space:]]*$1=/s|^#[[:space:]]*$1=.*|$1=$2|" .env
  else
    echo "$1=$2" >> .env
    echo "NOTE: $1 was not in template.env, appended at the end of .env" >&2
  fi
}

setenv BASE_URL "https://localhost:9443"
setenv NGINX_HTTP_PORT 9080
setenv NGINX_HTTPS_PORT 9443
setenv MYSQL_PASSWORD "$(openssl rand -hex 16)"
setenv MYSQL_ROOT_PASSWORD "$(openssl rand -hex 16)"
setenv REDIS_PASSWORD "$(openssl rand -hex 16)"
setenv ENCRYPTION_KEY "$(openssl rand -hex 32)"

# check: every variable must be active exactly once (values are not printed)
for v in BASE_URL NGINX_HTTP_PORT NGINX_HTTPS_PORT MYSQL_PASSWORD \
         MYSQL_ROOT_PASSWORD REDIS_PASSWORD ENCRYPTION_KEY; do
  printf '%-22s %s\n' "$v" "$(grep -c "^$v=" .env)"
done
```

Every line of the check must end with `1`. A `0` means the variable is still commented out or missing, a `2` or more means it is defined twice (the last definition wins, remove the duplicate).

Notes:

- **`BASE_URL` is mandatory** and must be **exactly** the URL you type in the browser (scheme, host and port). A mismatch causes wrong redirects and CSRF errors.
- `MYSQL_PASSWORD` must be alphanumeric (no special characters), as upstream requires. `openssl rand -hex` guarantees that.
- Do this **before the first start**. The database is initialised with these passwords on first boot; changing them afterwards without recreating the volume breaks the connection.
- Many variables are **commented out** in the upstream template (for example `# NGINX_HTTP_PORT=80`). `setenv` uncomments them. A variable that is absent from the template is appended at the end of `.env` and reported with a `NOTE`.
- `setenv` must be defined in every new terminal where you use it. Do not use values containing `|` or `&` (the generated ones never do).
- If you already ran an earlier version of these commands, simply start again from `cp upstream/template.env .env`. This is safe **before the first start**, since the database has not been initialised with any password yet.
- Keep `CORE_TAG` and `MODULES_TAG` as copied from the template. They pin the image versions. Do not replace them with `latest`.

Make sure these entries are in the repository `.gitignore`:

```
.env
misp/installation/upstream/
```

### 2.2 TLS certificate (self-signed)

Upstream detects TLS automatically: **if `ssl/cert.pem` and `ssl/key.pem` exist, HTTPS is enabled; otherwise SSL is disabled.** MISP API keys travel in HTTP headers, so keep HTTPS on, even for a POC.

```bash
cd upstream
mkdir -p ssl
openssl req -x509 -subj '/CN=localhost' -nodes -newkey rsa:4096 \
  -keyout ssl/key.pem -out ssl/cert.pem -days 365 \
  -addext "subjectAltName = DNS:localhost, IP:127.0.0.1, IP:::1"
```

`misp-nginx` runs as a **non-root user (uid/gid 101)** and mounts `./ssl` read-only, so the key must be readable by it. If `key.pem` is owned by your user with mode `600`, HTTPS will not work:

```bash
sudo chgrp 101 ssl/key.pem && chmod 640 ssl/key.pem
# if gid 101 already belongs to an unrelated group on your host, use an ACL instead:
# sudo setfacl -m u:101:r ssl/key.pem
```

Your browser will warn about the self-signed certificate. That is expected.

## 3. Start

All commands run from `misp/installation/upstream`. A small shell function avoids retyping the long compose command:

```bash
cd misp/installation/upstream

dc() {
  docker compose -p misp \
    --env-file ../.env \
    -f docker-compose.yml \
    -f ../docker-compose.local.yml "$@"
}
```

(Redefine `dc` in every new terminal.)

Check what Compose understood **before** starting anything:

```bash
dc config --services                       # confirm the service names
dc config | grep -B1 -A6 "ports:"
```

You should see `host_ip: 127.0.0.1` for both published ports, and only two published ports in total. The container-side ports must be `8080` and `8443`: the `misp-nginx` image runs as a non-root user and exposes those, not 80/443 (confirm with `docker image inspect ghcr.io/misp/misp-docker/misp-nginx:latest --format '{{json .Config.ExposedPorts}}'`). Then:

```bash
dc pull
dc up -d
dc logs -f misp-core        # Ctrl+C to leave the logs
```

The first start takes **several minutes**: `misp-core` initialises the database and loads its default data (taxonomies, galaxies, warning lists). A page that does not answer yet is not necessarily a failure.

## 4. Verify

```bash
dc ps                                                    # all services Up / healthy
ss -tlnp | grep -E ':(9080|9443)\b'                      # must show 127.0.0.1, NOT 0.0.0.0
curl -skI https://127.0.0.1:9443/users/login | head -1   # expect an HTTP 200
```

Then check that the background workers are alive (see [Low-memory tuning](#low-memory-tuning) for what they are): in the web interface, **Administration > Jobs > Worker Status**.

## 5. First login

Open <https://localhost:9443> and log in with the upstream defaults:

- User: `admin@admin.test`
- Password: `admin`

**Change this password immediately** (top-right menu, *My Profile* > *Change password*). If you are locked out, reset it from the container (verify the path on your image):

```bash
dc exec misp-core /var/www/MISP/app/Console/cake Password admin@admin.test '<new-password>'
```

Store the new password in a password manager right away (never in Git).

### Create an API key for automation

Wazuh and Shuffle will query MISP through its REST API. Do **not** use the admin account for this.

1. Create a dedicated user (for example `automation@<your-domain>`) with the minimum role needed to read attributes.
2. Create an authentication key for that user (profile, *Auth keys*).
3. **Copy the key immediately: MISP shows it only once.**
4. Test it:

```bash
curl -sk https://127.0.0.1:9443/attributes/restSearch \
  -H "Authorization: <your-key>" \
  -H "Accept: application/json" \
  -H "Content-Type: application/json" \
  -d '{"returnFormat":"json","limit":1}'
```

A JSON answer (even an empty one) means the key works.

### Enable a few feeds (optional)

Feeds fill MISP with external indicators but increase RAM and disk usage. Start with two or three (for example the CIRCL OSINT feed): *Sync Actions > List Feeds*, load the default feed metadata, enable, then fetch. Stagger the fetch times rather than running everything at once.

## 6. Remote access through an SSH tunnel

On a server, the ports are only reachable from the server itself. Open a tunnel from your laptop, keeping the **same local port** as `BASE_URL`:

```bash
ssh -N -L 9443:localhost:9443 user@server
```

Then browse to <https://localhost:9443> on your laptop. `localhost` in the `-L` argument is resolved **on the server**. If you choose a different local port, `BASE_URL` no longer matches and MISP will misbehave.

## Low-memory tuning

MISP runs happily on 4 GB at small scale, and its footprint depends mostly on the background workers, the number of feeds and the number of API users. Upstream starts **21 worker processes** by default (5 default, 5 prio, 5 email, 1 update, 5 cache), which is generous for a lab.

| Worker queue | Variable | Upstream default | Lab value |
|---|---|---|---|
| `default` | `NUM_WORKERS_DEFAULT` | 5 | 2 |
| `prio` | `NUM_WORKERS_PRIO` | 5 | 2 |
| `email` | `NUM_WORKERS_EMAIL` | 5 | 1 |
| `update` | `NUM_WORKERS_UPDATE` | 1 | 1 |
| `cache` | `NUM_WORKERS_CACHE` | 5 | 1 |

Each value is the number of jobs that queue can process **in parallel**. Fewer workers means less memory but longer waiting time under load; the queues stay independent, so a slow feed import does not block urgent (`prio`) jobs.

Use the `setenv` function from step 2.1 (redefine it if you opened a new terminal). It uncomments the template's lines if they are commented out, and appends the variables if the template does not have them.

```bash
# run from misp/installation (the directory that contains .env),
# then go back to upstream/ for the `dc` commands below

setenv NUM_WORKERS_DEFAULT 2
setenv NUM_WORKERS_PRIO 2
setenv NUM_WORKERS_EMAIL 1
setenv NUM_WORKERS_UPDATE 1
setenv NUM_WORKERS_CACHE 1

grep -E '^NUM_WORKERS_' .env       # each variable must appear once
```

Settings driven by environment variables are enforced **at every start of `misp-core`**, so recreate the container to apply them, then check that they arrived:

```bash
dc up -d
dc exec misp-core env | grep NUM_WORKERS
```

Optionally cap the container memory: uncomment the `misp-core` block in `docker-compose.local.yml` (`mem_limit: 5g`), then `dc up -d`. Measure before and after with `docker stats`.

## Stop and reset

```bash
dc stop                 # pause, keep everything
dc down                 # remove containers, KEEP the data volumes
dc down --volumes       # remove containers AND named volumes (database): irreversible
```

`dc down --volumes` does not delete the bind-mounted directories next to `docker-compose.yml` (`configs`, `logs`, `files`, `gnupg`, `ssl`). Remove them by hand for a full reset.

## Backup and restore

Upstream documents a volume-archive method and states that it is **not battle-tested**. Adapt it carefully. Our project name is `misp`, so the database volume is `misp_mysql_data` (upstream's example uses `misp-docker_mysql_data`). Find the real path with:

```bash
docker volume inspect misp_mysql_data --format '{{ .Mountpoint }}'
```

Procedure: `dc down`, archive that directory with `tar` (as root), `dc up -d`. Also back up `upstream/configs`, `upstream/files` and `upstream/gnupg`. **Test a restore at least once** before relying on it.

## Upgrade

Upstream's advice is `docker compose pull`. For a reproducible lab:

1. Note the new target (`CORE_TAG`, `MODULES_TAG` in the new `template.env`).
2. Back up (see above).
3. `git -C upstream pull`, compare `upstream/template.env` with your `.env` (new variables appear regularly), update the tags.
4. `dc pull && dc up -d`.
5. Record the new commit and tags in the table below.

Do **not** delete the `upstream/` directory to upgrade: the bind-mounted data lives inside it.

## Known limitations

- **Self-signed certificate.** Browsers warn, and clients such as Wazuh or Shuffle need to trust it (or be told to skip verification in a lab only). A real certificate is a production improvement.
- **Default admin credentials until you change them** (`admin@admin.test` / `admin`). Change them at first login.
- **Mail is not configured.** The bundled relay does not deliver to the outside world, so notification e-mails will not reach anyone without further setup.
- **Upstream compose is a starting point**, not a hardened production setup. See the *Production* section of the upstream README.
- **Resources are not tuned by default.** The worker settings and memory cap above are suggestions to validate with `docker stats`.
- **MISP-Guard, LDAP/OIDC/AAD authentication and stunnel are not enabled.** They are documented upstream if you need them.
- **Feeds are not enabled by default.** Enabling many of them can exhaust the memory of a 16 GB host shared with other tools.

## Troubleshooting

| Symptom | Check |
|---|---|
| `port is already allocated` | `ss -tlnp \| grep -E '9080\|9443'`, or change `NGINX_HTTP_PORT` / `NGINX_HTTPS_PORT` in `.env` |
| Page does not load right after `up` | `dc ps` and `dc logs -f misp-core`; the first start takes several minutes |
| HTTPS fails or `misp-nginx` restarts in a loop | `key.pem` not readable by uid/gid 101 (see step 2.2), or `ssl/` missing |
| Browser is redirected to a wrong URL, or CSRF errors | `BASE_URL` in `.env` differs from the URL in the browser (scheme, host, port) |
| `start_interval` does not match any of the regexes | Docker is too old: update Docker Engine and the Compose plugin |
| `pull access denied` or `manifest unknown` | Check access to `ghcr.io`; check that `CORE_TAG` / `MODULES_TAG` exist at <https://github.com/orgs/MISP/packages> |
| Database authentication errors after editing `MYSQL_PASSWORD` | The database was already initialised with the old password. Restore the old value, or reset with `dc down --volumes` (**loses data**) |
| Feed never updates, jobs pile up | *Administration > Jobs > Worker Status*: a queue with 0 workers, or stuck workers; check `NUM_WORKERS_*` |
| `.env` change has no effect | Recreate the container: `dc up -d`; verify with `dc exec misp-core env` |
| `ERR_EMPTY_RESPONSE`, or `curl` prints nothing, although `ss` shows the ports open | The override maps to the wrong container-side ports. They must be `8080` and `8443` (see step 3), not 80/443 |
| Ports published on `0.0.0.0` | The `-f ../docker-compose.local.yml` flag is missing, or Compose is older than 2.24 |
| Build or start still fails | Follow the upstream section *"The image build fails or the image builds, but the container fails to start"* and attach your logs to an issue |

## Deployed version

| Date | misp-docker commit | `CORE_TAG` | `MODULES_TAG` | Host |
|---|---|---|---|---|
| | | | | |
