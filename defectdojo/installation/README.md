# DefectDojo: Installation (POC)

Deploys [DefectDojo](https://github.com/DefectDojo/django-DefectDojo) with Docker Compose as one of the VulnFlow building blocks. DefectDojo is the central place where findings from every scanner (Nessus, Trivy, ...) are imported, deduplicated and tracked.

This is a **proof of concept** setup, not a hardened production deployment. See [Known limitations](#known-limitations).

## Layout

```
defectdojo/installation/
├── README.md                  # this file
├── docker-compose.local.yml   # our override: ports bound to 127.0.0.1
├── .env.example               # template, copy to .env (git-ignored)
└── upstream/                  # pinned clone of the official repo (git-ignored)
```

We do **not** edit the upstream `docker-compose.yml`. Our changes live in `docker-compose.local.yml`, so the upstream clone stays clean and can be upgraded by re-cloning a newer tag.

## What gets started

| Service | Role |
|---|---|
| `nginx` | Web entry point, the only service with published ports |
| `uwsgi` | The DefectDojo application |
| `celeryworker` | Background jobs (large imports, deduplication) |
| `celerybeat` | Scheduler for periodic jobs |
| `valkey` | Message broker and cache |
| `postgres` | Database |
| `initializer` | Runs once: prepares the database and creates the `admin` user |

## Prerequisites

- Docker Engine with the Compose plugin, **Compose >= 2.24** (check: `docker compose version`)
- `git` and `openssl`
- Free ports `8080` and `8443` on localhost (check: `ss -tlnp | grep -E ':(8080|8443)\b'`)

## 1. Clone upstream at a pinned version

```bash
cd defectdojo/installation

# List the latest release tags and pick one
git ls-remote --tags --refs https://github.com/DefectDojo/django-DefectDojo \
  | sed 's#.*/##' | sort -V | tail -5

export DOJO_VERSION=<tag-you-picked>
git clone --depth 1 --branch "$DOJO_VERSION" \
  https://github.com/DefectDojo/django-DefectDojo upstream
```

Pinning a tag makes the deployment reproducible. Write the version you used in the table at the bottom of this file.

## 2. Configure secrets

The upstream compose file ships **public default values** for `DD_SECRET_KEY` and `DD_CREDENTIAL_AES_256_KEY`. Anyone can read them on GitHub, so always override them. Do this **before the first start**: the AES key encrypts stored credentials, and changing it later can make existing data unreadable.

```bash
cp .env.example .env
chmod 600 .env

sed -i "s|^DD_SECRET_KEY=.*|DD_SECRET_KEY=$(openssl rand -hex 32)|" .env
sed -i "s|^DD_CREDENTIAL_AES_256_KEY=.*|DD_CREDENTIAL_AES_256_KEY=$(openssl rand -hex 16)|" .env
sed -i "s|^DJANGO_VERSION=.*|DJANGO_VERSION=${DOJO_VERSION}|" .env
sed -i "s|^NGINX_VERSION=.*|NGINX_VERSION=${DOJO_VERSION}|" .env
```

Make sure `.env` and `upstream/` are in the repository `.gitignore`:

```
.env
defectdojo/installation/upstream/
```

> The image tags on Docker Hub should match the git tag. If `pull` fails with "manifest unknown", check the available tags on Docker Hub and adjust `DJANGO_VERSION` / `NGINX_VERSION` in `.env`.

## 3. Start

All commands run from `defectdojo/installation/upstream`. A small shell function avoids retyping the long compose command:

```bash
cd upstream

dc() {
  docker compose -p defectdojo \
    --env-file ../.env \
    -f docker-compose.yml \
    -f ../docker-compose.local.yml "$@"
}
```

(Redefine `dc` in every new terminal.)

Check what Compose understood **before** starting anything:

```bash
dc config | grep -B1 -A6 "ports:"
```

You should see `host_ip: 127.0.0.1` for both ports, and only two published ports in total. Then:

```bash
dc pull
dc up -d
dc logs -f initializer      # Ctrl+C to leave the logs
```

The first start takes several minutes: the `initializer` builds the database before the other services start.

## 4. Verify

```bash
dc ps                                   # all services Up; initializer Exited (0)
ss -tlnp | grep -E ':(8080|8443)\b'     # must show 127.0.0.1, NOT 0.0.0.0
curl -sI http://127.0.0.1:8080 | head -1
```

## 5. First login

The `admin` password is generated once and printed in the initializer logs:

```bash
dc logs initializer | grep "Admin password:"
```

Store it in a password manager right away (never in Git). Open <http://localhost:8080> and log in as `admin`.

Lost the password? Reset it:

```bash
dc exec -it uwsgi ./manage.py changepassword admin
```

## 6. Remote access through an SSH tunnel

On a server, the ports are only reachable from the server itself. Open a tunnel from your laptop:

```bash
ssh -N -L 8080:localhost:8080 user@server
```

Then browse to <http://localhost:8080> on your laptop. `localhost` in the `-L` argument is resolved **on the server**.

## Stop and reset

```bash
dc stop                 # pause, keep everything
dc down                 # remove containers, KEEP the data volumes
dc down --volumes       # remove containers AND all data (database, media): irreversible
```

## Known limitations

- **Database password is the upstream default** (`defectdojo`). PostgreSQL is not published outside the Compose network, so the risk is limited for a POC. If you change it, set **both** `DD_DATABASE_PASSWORD` and `DD_DATABASE_URL` consistently, otherwise the application cannot connect.
- **No TLS in this setup.** Traffic stays on localhost or inside the SSH tunnel. A reverse proxy with real certificates is a production improvement.
- **`DD_ALLOWED_HOSTS` defaults to `*`.** Acceptable behind localhost + tunnel, to be restricted in production.
- **Upstream compose is meant for evaluation**, not production, as stated in its own header. See the official [Running in Production](https://docs.defectdojo.com/en/open_source/installation/running-in-production/) guide.
- **Resources are not tuned.** The stack runs seven containers; memory limits are not set.

## Troubleshooting

| Symptom | Check |
|---|---|
| `port is already allocated` | `ss -tlnp \| grep 8080`, or set `DD_PORT` in `.env` |
| Page does not load right after `up` | `dc ps`; wait for the `initializer` to finish |
| `manifest unknown` on pull | Docker Hub tag differs from the git tag, see step 2 |
| Ports published on `0.0.0.0` | The `-f ../docker-compose.local.yml` flag is missing, or Compose is older than 2.24 |
| Application cannot reach the database | Inconsistent `DD_DATABASE_PASSWORD` / `DD_DATABASE_URL` |

## Deployed version

| Date | Upstream tag | Host |
|---|---|---|
| | | |
