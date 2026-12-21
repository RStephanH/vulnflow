# DefectDojo: Installation with Ansible (POC)

Ansible version of the manual DefectDojo installation README (VulnFlow building block). It deploys [DefectDojo](https://github.com/DefectDojo/django-DefectDojo) with Docker Compose on a **Debian** server or VM, with **Docker CE from Docker's official repository** (not Debian's `docker.io`).

Result: the web interface is served **over HTTPS only**, with a **self-signed certificate generated once**, on the **address you choose** (`defectdojo_bind_ip`). Same goal as the manual README: **encrypt the traffic**. This is a **proof of concept**, not a hardened production deployment (see [Known limitations](#known-limitations)).

This repository only covers **DefectDojo**. MISP and Shuffle are added later, one at a time.

## Layout

```
ansible-vulnflow/
├── README.md
├── ansible.cfg                       # default inventory and roles path
├── requirements.yml                  # Ansible collections needed (community.docker)
├── .ansible-lint
├── inventory/
│   ├── hosts.yml                     # WHICH machines (and how to reach them)
│   └── group_vars/
│       └── vulnflow.yml              # variables you decide (version, bind address, ...)
├── playbooks/
│   └── defectdojo.yml                # WHAT to run, on which group, with which roles
└── roles/
    ├── docker/                       # Docker CE from Docker's apt repository
    │   ├── defaults/main.yml
    │   └── tasks/main.yml
    └── defectdojo/
        ├── defaults/main.yml         # default values of every variable
        ├── files/docker-compose.local.yml   # our override (own cert, HTTPS only, bind address)
        └── tasks/main.yml            # the steps of the manual README
```

On the **target server** the result is the same tree as the manual README:

```
/opt/vulnflow/defectdojo/             # "installation directory" (defectdojo_install_dir)
├── docker-compose.local.yml
├── .env                              # secrets, mode 600, generated once
├── ssl/
│   ├── nginx.crt
│   └── nginx.key
└── upstream/                         # pinned clone of the official repo
```

As in the manual version, **no upstream file is edited**; HTTPS comes from upstream's own `docker-compose.override.https.yml`, and our changes live in `docker-compose.local.yml`.

## Ansible vocabulary used here

| Term | Meaning |
|---|---|
| Control node | The machine where you run `ansible-playbook` |
| Managed node / target | The Debian server or VM being configured (needs SSH, `sudo`, `python3`) |
| Inventory | The list of machines, grouped (`inventory/hosts.yml`) |
| Playbook | A file saying "on this group, run these roles/tasks" |
| Role | A folder with a fixed structure (`tasks/`, `defaults/`, `files/`) grouping the tasks of one subject. The `docker` role will be reused for MISP and Shuffle |
| Task / module | One action, done by a module (`apt`, `git`, `copy`, ...) |
| Idempotent | Re-running changes nothing if the state is already right. `ok` = nothing to do, `changed` = something was done |
| `become` | Run as root through `sudo` |
| Tag | A label to run only some tasks (`--tags docker`) |

## Ways to install software with Ansible (and which one is used here)

| Method | Typical modules | Used here for |
|---|---|---|
| **1. Package from the distribution repository** (apt on Debian). Packages are signed and maintained by Debian; versions are older but stable. | `ansible.builtin.apt` (or the generic `ansible.builtin.package`) | `git`, `openssl`, `curl`, `ca-certificates` |
| **2. Package from a third-party repository.** Add the vendor's signed repository, then install with apt. Gives the vendor's current versions and updates through `apt upgrade`. | `ansible.builtin.deb822_repository` (+ `apt`) | **Docker CE** |
| **3. Installation script** (`curl ... \| sh`, e.g. `get.docker.com`). Quick, but the script's content can change, it is not idempotent by nature (you guard it with `creates:`), and you run remote code as root. | `get_url` + `command`/`shell` | Not used (documented for comparison) |
| **4. Source / archive / binary.** Clone a git tag, download an archive or a binary. Pin versions and ideally verify a checksum. | `git`, `get_url`, `unarchive` | DefectDojo upstream (`git`, pinned tag) |
| **5. Containers.** The "package" is an image pulled from a registry and started by Compose. | `community.docker.docker_compose_v2` | DefectDojo itself |

Useful `apt` states: `present` (install if missing), `latest` (always upgrade), `absent` (remove). `update_cache: true` refreshes the package index first.

## What gets started

| Service | Role |
|---|---|
| `nginx` | Web entry point (HTTPS), the only service with a published port |
| `uwsgi` | The DefectDojo application |
| `celeryworker` | Background jobs (large imports, deduplication) |
| `celerybeat` | Scheduler for periodic jobs |
| `valkey` | Message broker and cache |
| `postgres` | Database |
| `initializer` | Runs once: prepares the database and creates the `admin` user |

## Prerequisites

**Control node:** `ansible-core` (>= 2.15) and `git`, plus the collection:

```bash
ansible-galaxy collection install -r requirements.yml
```

**Target (Debian 11, 12 or 13):** SSH access with a key, a user allowed to run `sudo`, `python3` installed, outbound access to `download.docker.com`, `github.com` and Docker Hub, and a **fixed IP** if you bind to a network address. Port `8443` must be free on the chosen address.

## Mapping with the manual README

| Manual README step | Ansible task(s) |
|---|---|
| Prerequisites (Docker, git, openssl, Compose >= 2.24) | role `docker`; `apt` for git/openssl; `assert` on the Compose version |
| 1. Clone upstream at a pinned version | `git` with `version: defectdojo_version`, `depth: 1` |
| 2.1 Environment file | `copy` with `force: false` (secrets generated once) + `lineinfile` (versions, address, port) |
| 2.2 Bind address | `defectdojo_bind_ip` written into `.env` |
| 2.3 Self-signed certificate | `command: openssl req ...` with `creates:` |
| 3.2 Pull and key permissions | `docker_compose_v2_pull`, then `docker run ... id -g` to find nginx's group, then `file` (mode 640) |
| 3.3 Start | `docker_compose_v2` |
| 4. Verify | `uri` (certificate checked without `-k`), fingerprint comparison, port 8080 closed |
| 5. Admin password | optional task, `--tags admin_password` |

## 1. Configure

Pick the version (list recent tags):

```bash
git ls-remote --tags --refs https://github.com/DefectDojo/django-DefectDojo | sed 's#.*/##' | sort -V | tail -5
```

Edit `inventory/hosts.yml` (server address and SSH user) and `inventory/group_vars/vulnflow.yml`:

| Variable | Meaning |
|---|---|
| `defectdojo_version` | Upstream git tag (also used as Docker Hub image tag, see `defectdojo_image_tag`) |
| `defectdojo_bind_ip` | `127.0.0.1` (this machine only) or the IP of an **internal** interface. Never `0.0.0.0` (the playbook refuses it) |
| `defectdojo_extra_sans` | Extra certificate names, e.g. `["DNS:dojo.example.lan"]` |
| `defectdojo_install_dir` | Installation directory (default `/opt/vulnflow/defectdojo`) |

**The certificate must list every address or name used to reach DefectDojo.** `localhost`, `127.0.0.1`, `::1` and `defectdojo_bind_ip` are added automatically.

## 2. Run

From the repository root:

```bash
ansible -m ping vulnflow -K                        # can Ansible reach the server? (-K asks the sudo password)
ansible-playbook playbooks/defectdojo.yml --syntax-check
ansible-playbook playbooks/defectdojo.yml -K       # real run
```

The first run takes several minutes (Docker install, image pulls, database initialisation). Only run Docker or DefectDojo: `--tags docker` or `--tags defectdojo`.

Re-running is safe: secrets and certificate are **not** regenerated, and tasks report `ok` when nothing needs to change.

## 3. Verify

The playbook already checks that the interface answers over HTTPS with **our** certificate (verified against `ssl/nginx.crt`, no `-k`), that the served fingerprint is identical to the file, and that plain HTTP on 8080 is not published. If `defectdojo_bind_ip` is a network address, also test from another machine (copy only `nginx.crt`, never the key):

```bash
curl -sI --cacert nginx.crt https://<bind-ip>:8443/ | head -1
```

## 4. First login

The `admin` password is generated once. Display it, then store it in a password manager (never in Git):

```bash
ansible-playbook playbooks/defectdojo.yml -K --tags admin_password
```

Open `https://<bind-ip>:8443` (the browser warns because no known authority signed the certificate: accept it for this POC or import `nginx.crt`). Change the `admin` password after the first login.

Lost the password? On the server:

```bash
sudo docker compose -p defectdojo --env-file /opt/vulnflow/defectdojo/.env -f /opt/vulnflow/defectdojo/upstream/docker-compose.yml -f /opt/vulnflow/defectdojo/upstream/docker-compose.override.https.yml -f /opt/vulnflow/defectdojo/docker-compose.local.yml exec -it uwsgi ./manage.py changepassword admin
```

## 5. Access from another machine

If `defectdojo_bind_ip` is a network address, browse to `https://<bind-ip>:8443`. If it is `127.0.0.1`, open an SSH tunnel from your laptop and browse to `https://localhost:8443`:

```bash
ssh -N -L 8443:localhost:8443 user@server
```

## Exposing DefectDojo on a network

- **`ufw` does not protect published Docker ports** (Docker writes its own iptables rules ahead of ufw's). Limit exposure with the interface choice, network segmentation and, if needed, the `DOCKER-USER` chain; test from a machine that must be **blocked**.
- Choose an **internal** interface, never `0.0.0.0`, and a **fixed address** (a changed IP breaks both the port binding and the certificate).
- Change the `admin` password right after the first login.
- Only `nginx` is published; PostgreSQL and Valkey stay inside the Compose network.
- Optional hardening: `DD_ALLOWED_HOSTS` defaults to `*`; restrict it in `.env` and test the login afterwards (a wrong value gives "Bad Request (400)").

## About the certificate

- Encrypts the traffic; no authority vouches for it, so browsers warn (accept or import `ssl/nginx.crt`).
- **Stable on purpose**: generated once, unlike upstream's generator which creates a new one at every nginx start.
- **API clients** (`curl`, Shuffle, ...) should use `--cacert /opt/vulnflow/defectdojo/ssl/nginx.crt` rather than `-k`, and reach DefectDojo at an address listed in the certificate.
- Validity: 365 days (`defectdojo_cert_days`). Check: `sudo openssl x509 -in /opt/vulnflow/defectdojo/ssl/nginx.crt -noout -enddate`.

### Renewing the certificate, or adding an address

Update `defectdojo_extra_sans` / `defectdojo_bind_ip` if needed, delete the old certificate and re-run (the `creates:` guard then lets the task regenerate it, and the key permissions are re-applied automatically):

```bash
ansible vulnflow -K -b -m ansible.builtin.file -a "path=/opt/vulnflow/defectdojo/ssl/nginx.crt state=absent"
ansible-playbook playbooks/defectdojo.yml -K --tags defectdojo
```

Then restart nginx so it loads the new files, and distribute the new `nginx.crt` to every client that trusts it:

```bash
sudo docker compose -p defectdojo --env-file /opt/vulnflow/defectdojo/.env -f /opt/vulnflow/defectdojo/upstream/docker-compose.yml -f /opt/vulnflow/defectdojo/upstream/docker-compose.override.https.yml -f /opt/vulnflow/defectdojo/docker-compose.local.yml restart nginx
```

## Stop and reset

Same commands as the manual README, on the server (replace `stop` by `down`, or `down --volumes` to also erase **all data**, irreversible):

```bash
sudo docker compose -p defectdojo --env-file /opt/vulnflow/defectdojo/.env -f /opt/vulnflow/defectdojo/upstream/docker-compose.yml -f /opt/vulnflow/defectdojo/upstream/docker-compose.override.https.yml -f /opt/vulnflow/defectdojo/docker-compose.local.yml stop
```

## Known limitations

- Self-signed certificate; manual renewal; certificate tied to the addresses listed at creation.
- Network exposure is not firewalled by this setup.
- Database password is the upstream default (`defectdojo`), PostgreSQL is not published. If you change it, set **both** `DD_DATABASE_PASSWORD` and `DD_DATABASE_URL`.
- `DD_ALLOWED_HOSTS` defaults to `*`.
- Upstream's compose is meant for evaluation; see the official [Running in Production](https://docs.defectdojo.com/en/open_source/installation/running-in-production/) guide.
- Resources are not tuned (seven containers, no memory limits).
- The `docker` role removes Debian's own Docker packages (`docker.io`, `containerd`, `runc`, ...) before installing Docker CE. Set `docker_remove_conflicting: false` to skip this.
- This project was linted (`ansible-lint`, production profile) and syntax-checked, but **not yet run against a real Debian host**. Run it first on a test VM.
- The `docker-compose.local.yml` shipped here is rebuilt from the manual README's description; if you already have your own, replace `roles/defectdojo/files/docker-compose.local.yml`.

## Troubleshooting

| Symptom | Check |
|---|---|
| `Missing sudo password` | Add `-K` |
| `community.docker ... not found` | `ansible-galaxy collection install -r requirements.yml` |
| `deb822_repository` fails (python-debian) | The `python3-debian` prerequisite task must have run on the target |
| `Docker Compose >= 2.24 is required` | The Docker CE install failed or an older plugin is installed |
| Pull fails with `manifest unknown` | Docker Hub tag differs from the git tag: set `defectdojo_image_tag` |
| nginx `Permission denied` on the key | Check `ls -ln /opt/vulnflow/defectdojo/ssl/nginx.key` against the group printed by `docker run --rm --entrypoint id defectdojo/defectdojo-nginx:<tag>` |
| Name mismatch error on `curl` | The address is not in the certificate: add it to `defectdojo_extra_sans`, renew |
| `cannot assign requested address` | `defectdojo_bind_ip` is not an address of the server |
| `port is already allocated` | Port 8443 is used: change `defectdojo_tls_port` |
| Web check times out | `sudo docker ps`, then the logs of `initializer`/`nginx`; the first start can exceed several minutes |

## Deployed version

| Date | Upstream tag | Bind address | Certificate expiry | Host |
|---|---|---|---|---|
| | | | | |
