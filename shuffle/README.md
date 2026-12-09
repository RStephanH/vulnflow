# Shuffle: Installation (POC)

Deploys [Shuffle](https://github.com/Shuffle/Shuffle) with Docker Compose as one of the VulnFlow building blocks. Shuffle is the automation (SOAR) platform: it receives alerts (for example from Wazuh through a webhook), calls the other tools (MISP, DefectDojo, GLPI...) through "apps", and chains the steps in workflows.

The web interface is served **over HTTPS only**, with a **self-signed certificate that we generate ourselves**, on the **network address you choose** (`SHUFFLE_BIND_IP`): `127.0.0.1` for this machine only, or the IP of a network interface to make it reachable from that network. The goal of the certificate is to **encrypt the traffic**.

This is a **proof of concept** setup, not a hardened production deployment. See [Known limitations](#known-limitations).

> **Resources: read this before installing.** Upstream's lab minimum is 2 vCPU, 4 GB of RAM and 30 GB of disk. For production it asks for 8+ GB of RAM and a 100+ GB SSD, recommends two or more servers, and warns that OpenSearch (Shuffle's database) is RAM-heavy. If Shuffle shares a machine with other tools (MISP, DefectDojo, Wazuh...), it can work, but **a dedicated VM, or more RAM, is clearly more comfortable**. We also deliberately leave the swap unchanged: see [Resources and swap](#resources-and-swap).

> **Throughout this document, "installation directory" means the directory that contains `upstream/`, `ssl/`, `data/` and `docker-compose.local.yml`.** Commands are always given relative to it, or to `upstream/` inside it.

## Layout

```
<installation dir>/
├── README.md                  # this file
├── docker-compose.local.yml   # our override: TLS proxy, closed ports, our .env
├── nginx/
│   └── shuffle.conf           # configuration of our TLS reverse proxy (no secret)
├── .env                       # generated from upstream/.env, holds secrets (git-ignored)
├── ssl/                       # our certificate and private key (git-ignored)
│   ├── shuffle.crt            #   NEXT TO upstream/, not inside it
│   └── shuffle.key
├── data/                      # persistent data (git-ignored)
│   ├── shuffle-database/      #   OpenSearch data
│   ├── shuffle-apps/          #   apps (hotload folder)
│   └── shuffle-files/         #   uploaded files
└── upstream/                  # clone of the official repo (git-ignored)
```

`ssl/`, `nginx/` and `data/` sit **next to** `upstream/`, not inside it. Compose resolves the paths of our override from `upstream/`, so it looks for `../ssl/shuffle.crt`. Keeping the data outside the clone means re-cloning `upstream/` to change version never destroys it.

We do **not** edit any upstream file. Our changes live in `docker-compose.local.yml`.

### Why a separate `.env`, and why `--env-file` is not enough

Two different mechanisms are at work:

- `--env-file ../.env` fills in the `${VARIABLES}` written inside the compose file (ports, paths...).
- `env_file:` inside a service injects variables **into the container**. Upstream's backend and Orborus use `env_file: .env`, a path read **in the upstream directory**, so they would otherwise load upstream's own `.env`, with its public default passwords.

Our override replaces both `env_file` entries so that **our** `.env` is the only one used.

### Why a TLS proxy of our own

Upstream's documentation says the frontend serves HTTPS on port 3443 with a self-signed certificate for `localhost`, and that its files live in the public repository (`./frontend/certs`). Changing it means editing the frontend's Dockerfile and rebuilding the image. A key that is published with the code protects nothing. The documented alternative is **an Nginx reverse proxy that you control**, which is what we use: our own `shuffle-tls` container holds **our** certificate and forwards to the frontend inside the Docker network. The frontend's own ports are not published.

## What gets started

| Service | Role | Published port |
|---|---|---|
| `shuffle-tls` | **Ours.** TLS entry point (Nginx) with our certificate | **`SHUFFLE_BIND_IP:3443`**, the only one |
| `frontend` | Web interface, and routing of `/api` to the backend | none |
| `backend` | The API and the engine (Go) | none |
| `orborus` | Takes execution jobs and launches the workers | none |
| `opensearch` | Database | none |
| `shuffle-security` | Optional second interface (incidents) | **not started** |
| workers and app containers | Started **on demand** by Orborus during executions, not listed in the compose file | none |

## Prerequisites

- Docker Engine with the Compose plugin, **Compose >= 2.24** (check: `docker compose version`)
- `git`, `openssl`, `curl`
- Port `3443` free on the address you choose (check: `ss -tlnp | grep ':3443\b'`)
- A kernel setting for OpenSearch, applied in step 2 (`vm.max_map_count`)
- **Outbound Internet access** from the machine. Shuffle downloads its apps and images at first start. Upstream lists these domains: `shuffler.io`, `github.com`, `raw.githubusercontent.com`, `ghcr.io`, `pkg-containers.githubusercontent.com`, `registry-1.docker.io`, `auth.docker.io`, `production.cloudflare.docker.com`, `dl-cdn.alpinelinux.org`. Behind a proxy, set `HTTP_PROXY` / `HTTPS_PROXY` in `.env`
- The hardware described in the note at the top of this file

## 1. Clone upstream and record the version

```bash
cd <installation dir>

git clone --depth 1 https://github.com/Shuffle/Shuffle upstream
git -C upstream log -1 --format='%h %cs'     # note this commit in the table at the bottom
```

Upstream recommends staying on the `latest` image tag (or `nightly` for experimental changes), and keeping the frontend and the backend on the **same** version if you ever pin one. Since `latest` moves, record what you actually run (step 3.2).

## 2. Prepare the host

OpenSearch needs a higher memory-map limit, and write access to its data folder (it runs as user `1000` in its container).

```bash
cd <installation dir>

sudo sysctl -w vm.max_map_count=262144
echo "vm.max_map_count=262144" | sudo tee /etc/sysctl.d/99-opensearch.conf

mkdir -p data/shuffle-database data/shuffle-apps data/shuffle-files
id -u                                         # your user id
sudo chown -R 1000:1000 data/shuffle-database
ls -ln data | head                            # shuffle-database must belong to 1000
```

If `id -u` already prints `1000`, the `chown` changes nothing and is harmless.

> Upstream also asks for `sudo swapoff -a`. **We do not do it**, on purpose. See [Resources and swap](#resources-and-swap) for the reasons, the risks and what to watch.

On WSL, `vm.max_map_count` may be lost when WSL restarts: reapply it if OpenSearch stops starting after a reboot.

## 3. Configure secrets, address and certificate

### 3.1 Environment file

Upstream's `.env` is the reference for every variable. We copy it, then change only what matters. **Do this before the first start.**

```bash
cd <installation dir>

cp upstream/.env .env
chmod 600 .env

# set a variable in .env:
#   1. replace the active line if there is one,
#   2. else uncomment the template's commented line,
#   3. else append the variable at the end of the file.
setenv() {
  if grep -q "^$1=" .env; then
    sed -i "s|^$1=.*|$1=$2|" .env
  elif grep -q "^#[[:space:]]*$1=" .env; then
    sed -i "0,/^#[[:space:]]*$1=/s|^#[[:space:]]*$1=.*|$1=$2|" .env
  else
    echo "$1=$2" >> .env
    echo "NOTE: $1 was not in upstream/.env, appended at the end of .env" >&2
  fi
}

INSTALL_DIR=$(pwd)

# Persistent data: ABSOLUTE paths, outside the clone
setenv DB_LOCATION "$INSTALL_DIR/data/shuffle-database"
setenv SHUFFLE_APP_HOTLOAD_LOCATION "$INSTALL_DIR/data/shuffle-apps"
setenv SHUFFLE_FILE_LOCATION "$INSTALL_DIR/data/shuffle-files"

# Master key that encrypts every credential saved in Shuffle
setenv SHUFFLE_ENCRYPTION_MODIFIER "$(openssl rand -hex 32)"

# OpenSearch password. OpenSearch refuses weak passwords, so we add an upper-case
# letter, a lower-case letter, digits and a symbol to the random part.
OS_PASS="Sh-$(openssl rand -hex 12)-9A"
setenv SHUFFLE_OPENSEARCH_PASSWORD "$OS_PASS"
setenv OPENSEARCH_INITIAL_ADMIN_PASSWORD "$OS_PASS"
unset OS_PASS

# URL used by the single-sign-on redirect (we do not use SSO, keep it consistent)
setenv SSO_REDIRECT_URL "https://localhost:3443"

# Our own settings (read by docker-compose.local.yml), appended once
cat >> .env <<'EOF'

# --- Local settings, not in upstream ---
# Address the HTTPS port is published on (see step 3.2)
SHUFFLE_BIND_IP=127.0.0.1
SHUFFLE_TLS_PORT=3443
EOF

# check: every variable must be active exactly once (values are not printed)
for v in DB_LOCATION SHUFFLE_APP_HOTLOAD_LOCATION SHUFFLE_FILE_LOCATION \
         SHUFFLE_ENCRYPTION_MODIFIER SHUFFLE_OPENSEARCH_PASSWORD \
         OPENSEARCH_INITIAL_ADMIN_PASSWORD SSO_REDIRECT_URL \
         SHUFFLE_BIND_IP SHUFFLE_TLS_PORT; do
  printf '%-36s %s\n' "$v" "$(grep -c "^$v=" .env)"
done
grep -c '^SHUFFLE_ENCRYPTION_MODIFIER=.\+' .env     # must print 1 (not empty)
```

Every line of the check must end with `1`. A `0` means the variable is missing or commented out, and `2` or more means it is defined twice (remove the duplicate). Run the block **once**: running it twice appends the local settings twice.

What these settings mean:

- **`SHUFFLE_ENCRYPTION_MODIFIER`** is the master secret that encrypts the credentials saved in apps (API keys for MISP, DefectDojo...). Upstream warns that if it is **lost or changed, every saved app authentication breaks** and must be re-entered, and that without a value the credentials are not encrypted at all. **Copy it to a password manager now**, and back up `.env`.
- **`SHUFFLE_OPENSEARCH_PASSWORD`** and **`OPENSEARCH_INITIAL_ADMIN_PASSWORD`** must be **identical**. OpenSearch uses the second one **only the first time it initialises its data**. Changing the password afterwards, without wiping `data/shuffle-database`, makes the backend unable to log in.
- **`OUTER_HOSTNAME`** is left at its default (`shuffle-backend`). Upstream's documentation suggests putting your server's address there, but the backend port is not published here, so Orborus and the workers must reach it by its **container name** on the internal Docker network. This is a deliberate deviation: if executions fail to reach the backend, see [Troubleshooting](#troubleshooting).
- **`SHUFFLE_SKIPSSL_VERIFY=true`** (upstream default) makes Shuffle skip certificate checks when it calls other services. This is what lets it talk to tools that use self-signed certificates (MISP, DefectDojo), at the price of no protection against an impostor. See [Known limitations](#known-limitations).

Make sure these entries are in the repository `.gitignore` **before your first `git add`**. A private key or a `.env` pushed to a public repository must be considered compromised:

```
<path-to-installation-dir>/.env
<path-to-installation-dir>/ssl/
<path-to-installation-dir>/data/
<path-to-installation-dir>/upstream/
```

### 3.2 Choose the address Shuffle listens on

`SHUFFLE_BIND_IP` decides **who can reach Shuffle**:

| Value | Reachable from |
|---|---|
| `127.0.0.1` (default) | This machine only. Use an SSH tunnel for remote access (step 7) |
| IP of a network interface | Every machine that can reach that network |
| `0.0.0.0` | Every interface, **including public ones. Avoid.** |

> **Start on `127.0.0.1`.** On a fresh Shuffle, **the first person who opens the interface creates the administrator account**: there is no default login. If you expose Shuffle on a network before creating yours, anyone who gets there first becomes administrator. Switch to a network address only **after** your admin account exists (see [Exposing Shuffle on a network](#exposing-shuffle-on-a-network)).

When you do want a network address, list the addresses of the machine and pick the **internal** one, a **fixed** address (a DHCP lease that changes breaks the certificate):

```bash
ip -4 -br addr
sed -i "s|^SHUFFLE_BIND_IP=.*|SHUFFLE_BIND_IP=<the-ip-you-picked>|" .env
```

### 3.3 TLS certificate (self-signed)

**The certificate must list every address or name used to reach Shuffle**, otherwise clients that check the name reject it. If you already know the network address you will use later, put it in now, so that you do not have to regenerate the certificate. From the installation directory:

```bash
mkdir -p ssl

BIND_IP=$(grep '^SHUFFLE_BIND_IP=' .env | cut -d= -f2)
EXTRA_IP=""      # optional: a network address you will use later, for example 192.168.1.20

SAN="DNS:localhost, IP:127.0.0.1, IP:::1, IP:${BIND_IP}"
[ -n "$EXTRA_IP" ] && SAN="${SAN}, IP:${EXTRA_IP}"

openssl req -x509 -subj '/CN=localhost' -nodes -newkey rsa:4096 \
  -keyout ssl/shuffle.key -out ssl/shuffle.crt -days 365 \
  -addext "subjectAltName = ${SAN}"

chmod 600 ssl/shuffle.key

# Check the names it contains
openssl x509 -in ssl/shuffle.crt -noout -ext subjectAltName
```

If users will reach Shuffle through a host name, append it to the list, for example `, DNS:shuffle.example.lan`.

No extra permission step is needed for the key: the Nginx image starts its main process as root and reads the key at startup. If your Docker runs in **rootless** mode, user numbers are shifted between the host and the container, and you must make sure the container can read `ssl/shuffle.key`.

## 4. Start

All commands run from `<installation dir>/upstream`. A small shell function avoids retyping the long compose command:

```bash
cd upstream

dc() {
  docker compose -p shuffle \
    --env-file ../.env \
    -f docker-compose.yml \
    -f ../docker-compose.local.yml "$@"
}
```

(Redefine `dc` in every new terminal. The order of the `-f` files matters: the last one wins.)

### 4.1 Check what Compose understood, before starting anything

```bash
dc config --services                        # confirm the service names (see the table above)
dc config | grep -B1 -A8 "ports:"           # ONE published port: 3443, host_ip = your SHUFFLE_BIND_IP
dc config | grep -c 'StrongShufflePassword321'   # must print 0: no public default password left
dc config | grep -n "docker.sock"           # information: which services get the Docker socket
```

If `shuffle-security` is not in the list of services, delete its block from `docker-compose.local.yml` (it would create an incomplete service).

### 4.2 Pull the images and record them

```bash
dc pull
docker images --digests | grep -E 'shuffle|opensearch|nginx'
```

Note the digests in the table at the bottom of this file: `latest` moves, the digests tell exactly what you run.

### 4.3 Start

```bash
dc up -d
dc logs -f backend          # Ctrl+C to leave the logs
```

The first start takes **several minutes**: OpenSearch initialises, and the backend downloads and builds the app images in the background. `connection refused` messages toward OpenSearch while the database boots, and an empty apps list at the beginning, are normal. If the first `up` ends with a message such as `dependency failed to start ... is unhealthy`, the service is only slow: wait for `dc ps` to show it healthy, then run `dc up -d` again.

## 5. Verify

Replace `<bind-ip>` with your `SHUFFLE_BIND_IP`:

```bash
dc ps                                                  # all services Up
ss -tlnp | grep -E ':(3001|3002|3443|3444|5001|9200)\b'   # ONLY <bind-ip>:3443
dc logs --tail=20 shuffle-tls                          # no [emerg] line
curl -sI --cacert ../ssl/shuffle.crt https://<bind-ip>:3443/ | head -1
```

The last command validates the certificate against our own file, **without** `-k`. A successful HTTP status line means the connection is encrypted and that the server presented exactly the certificate we created.

Check that the proxy serves **our** certificate. Both fingerprints must be identical:

```bash
openssl x509 -in ../ssl/shuffle.crt -noout -fingerprint -sha256

openssl s_client -connect <bind-ip>:3443 -servername <bind-ip> </dev/null 2>/dev/null \
  | openssl x509 -noout -fingerprint -sha256
```

Check that the backend answers through the proxy (upstream's own test returns a JSON with `"success": true`):

```bash
curl -s --cacert ../ssl/shuffle.crt https://<bind-ip>:3443/api/v1/checkusers
```

Plain HTTP and the other default ports must be closed. Each of these must fail with "connection refused":

```bash
curl -sI http://<bind-ip>:3001
curl -sI http://<bind-ip>:5001
curl -sk https://<bind-ip>:9200
```

If `SHUFFLE_BIND_IP` is a network address, also test **from another machine** on that network (copy only `ssl/shuffle.crt`, never the key):

```bash
curl -sI --cacert shuffle.crt https://<bind-ip>:3443/ | head -1
```

## 6. First login

Open `https://<bind-ip>:3443`. The browser warns because the certificate is not signed by a known authority (see [About the certificate](#about-the-certificate)): accept it for this POC, or import `ssl/shuffle.crt` into the browser.

1. **Create the administrator account**: there is no default username or password. Choose a strong password and store it in a password manager (never in Git). The first visit is what creates the account, so do it right away, before any network exposure.
2. Sign in with the same credentials.
3. Go to `/apps` and check that apps are listed. If the list stays empty after several minutes, see [Troubleshooting](#troubleshooting).
4. Build a quick test workflow with a **Webhook** or **Schedule** trigger and the **Shuffle Tools** or **HTTP** app, run it, and check that the execution completes. This proves that Orborus, the workers and the app containers work end to end.

Back up `SHUFFLE_ENCRYPTION_MODIFIER` if you have not already: without it, saved credentials cannot be recovered.

## 7. Access from another machine

**If `SHUFFLE_BIND_IP` is a network address:** browse directly to `https://<bind-ip>:3443` from any machine that can reach that network.

**If `SHUFFLE_BIND_IP` is `127.0.0.1`:** the port is only reachable from the server itself. Open an SSH tunnel from your laptop:

```bash
ssh -N -L 3443:localhost:3443 user@server
```

Then browse to `https://localhost:3443`. `localhost` in the `-L` argument is resolved **on the server**. Keep the same local port (3443) so that the address matches the certificate names.

## Exposing Shuffle on a network

Binding to a network address makes Shuffle reachable by every machine of that network. Typical reason: another tool (for example Wazuh) must call a Shuffle **webhook**. Before doing it:

- **Create the administrator account first** (step 6), then change the address.
- **`ufw` does not protect published Docker ports.** Docker writes its own iptables rules ahead of ufw's, so a rule such as `ufw deny 3443` has **no effect** on a published container port. Limit exposure with the choice of the interface (`SHUFFLE_BIND_IP`), with network segmentation, and, if needed, with rules in Docker's dedicated `DOCKER-USER` chain. The exact rules depend on your firewall stack: check them on the real host, and verify from a machine that must be **blocked**.
- **Choose an internal interface**, never a public one. Never use `0.0.0.0`.
- **Use a fixed address.** If the interface gets a new IP (DHCP), the port can no longer be published on the old one (Docker reports "cannot assign requested address") and the certificate no longer matches. Use a static address or a DHCP reservation.
- **The certificate must contain the new address.** If it does not, regenerate it (see below).
- **Only what you publish is exposed.** OpenSearch, the backend and the frontend stay inside the Docker network.
- **Webhook clients must trust the certificate**, or be told to skip verification in a lab only. Test the first webhook call (for example from Wazuh) when you set up that integration: whether the calling tool verifies the certificate has not been checked here.

After changing `SHUFFLE_BIND_IP`, run `dc up -d`: Compose recreates `shuffle-tls` with the new published address.

## About the certificate

- **Purpose: encrypting the traffic between users (or other tools) and Shuffle.** Anyone sniffing the network sees only encrypted data.
- **What is not encrypted:** the traffic **between containers** stays on the internal Docker network in plain HTTP (browser to `shuffle-tls` is encrypted, `shuffle-tls` to the frontend and the backend is not). Upstream's documentation describes pointing Orborus at the HTTPS address to encrypt everything, which would also require Orborus to trust our certificate. We do not do it in this POC.
- **No certificate authority vouches for it**, so browsers warn. You can accept the warning, or import `ssl/shuffle.crt` into the browser or system trust store of each machine.
- **Stable on purpose.** Our certificate does not change when a container restarts, so clients can trust it once.
- **API and webhook clients** should verify the server against our file instead of disabling verification:

  ```bash
  curl --cacert /path/to/ssl/shuffle.crt https://<bind-ip>:3443/api/v1/...
  ```

  `curl -k` (skip verification) works too but removes the protection against an impostor server: use it only for a quick lab test.
- **Expiry: 365 days.** Check with `openssl x509 -in ssl/shuffle.crt -noout -enddate`.

### Renewing the certificate, or adding an address

From the installation directory:

```bash
BIND_IP=$(grep '^SHUFFLE_BIND_IP=' .env | cut -d= -f2)
EXTRA_IP=""      # optional extra address

SAN="DNS:localhost, IP:127.0.0.1, IP:::1, IP:${BIND_IP}"
[ -n "$EXTRA_IP" ] && SAN="${SAN}, IP:${EXTRA_IP}"

openssl req -x509 -subj '/CN=localhost' -nodes -newkey rsa:4096 \
  -keyout ssl/shuffle.key -out ssl/shuffle.crt -days 365 \
  -addext "subjectAltName = ${SAN}"
chmod 600 ssl/shuffle.key
```

Then, from `upstream/`: `dc restart shuffle-tls`, and distribute the new `shuffle.crt` to every client that trusts it.

## Resources and swap

### What upstream recommends

| Use | CPU | RAM | Disk |
|---|---|---|---|
| Testing / lab (minimum) | 2 vCPU | 4 GB | 30 GB |
| Production | 2+ vCPU (4+ for high throughput) | 8+ GB | 100+ GB SSD |

Upstream says OpenSearch is RAM-heavy, and recommends **two or more servers (VMs)** for production, even though everything works on one to start.

### Our recommendation

- **A dedicated VM for Shuffle**, or **more RAM** on the shared machine, is the comfortable setup. Shuffle (OpenSearch, backend, apps) is the most memory-hungry component of this stack.
- On a machine that already hosts other tools (MISP, DefectDojo, Wazuh...), add up the memory of **every** tool, not only Shuffle's. On a 16 GB host shared by three or four tools, the budget is tight and swap **will** be used.

### The swap decision

Upstream (and the OpenSearch documentation) recommend **disabling swap** (`sudo swapoff -a`), because swapping can slow OpenSearch down badly and make it unstable. **We deliberately do not change the swap on this POC**: we install, observe, and decide with real data. The reasons:

- On a shared machine, **without swap** a memory peak makes the kernel kill a process **it chooses**, which could be another tool's database.
- With swap, the same peak makes the machine slow for a while, then it recovers when the load ends.

Some protection may already exist: upstream's examples enable OpenSearch's memory lock (`bootstrap.memory_lock`), which keeps its heap out of swap. Check on your clone:

```bash
grep -n "memory_lock\|memlock" upstream/docker-compose.yml
```

### What can happen with swap kept on

| Scenario | Likelihood on a tight host | Effect |
|---|---|---|
| Idle memory moved to swap | High | The first action after a pause is slow |
| Memory peak (workflow burst + other tools busy) | Medium | Everything slows down, health checks fail, containers show `unhealthy`, a call times out |
| OpenSearch partly swapped (memory lock missing or failing) | Low to medium | Slow or unresponsive API, long Java pauses (Elasticsearch's documentation reports pauses of minutes) |
| RAM **and** swap full | Low | The kernel kills a process, possibly any container (Docker does not lower the priority of containers) |

In most cases the system keeps working, only slower, and recovers once the load drops. The worst case is the last one.

### What to watch

```bash
vmstat 1 5          # columns si / so: swap reads and writes per second
free -h
swapon --show
docker stats --no-stream
docker inspect --format '{{.Name}} OOMKilled={{.State.OOMKilled}}' $(docker ps -aq)
sudo dmesg -T | grep -i -E "out of memory|killed process"
```

| Observation | Meaning |
|---|---|
| `si` and `so` around 0, swap almost empty | Fine |
| `si` / `so` non-zero for several minutes | Memory pressure: act |
| Swap used durably above 1 to 2 GB (adjust to your machine) | You are beyond your memory budget |
| `OOMKilled=true` somewhere | A container was killed: reduce the load or add RAM |

### What to do if pressure shows up

In this order:

1. Reduce the load of the other tools, and the concurrent executions of Shuffle (`SHUFFLE_ORBORUS_EXECUTION_CONCURRENCY`).
2. Reduce OpenSearch's Java heap and cap its container memory: uncomment the optional block in `docker-compose.local.yml` (find the real variable names first, the commands are in that file), then `dc up -d`.
3. **Move Shuffle to a dedicated VM, or add RAM.**
4. As a last resort, follow upstream and disable swap (`sudo swapoff -a`, permanent through `/etc/fstab`), **but** only with strict memory budgets for every container, and watching for `OOMKilled`.

## Stop and reset

```bash
dc stop                 # pause, keep everything
dc down                 # remove containers, KEEP the data (it lives in ../data)
```

`dc down` does not touch `data/`, `ssl/` or `.env`. To **wipe the data** (database, apps, files), stop the stack, then empty the folders by hand:

```bash
dc down
sudo rm -rf ../data/shuffle-database/* ../data/shuffle-apps/* ../data/shuffle-files/*
```

After a wipe, OpenSearch initialises again with the password in `.env`, and **every workflow, account and saved credential is gone**.

## Backup

Back up, with the stack stopped:

- `data/shuffle-database` (OpenSearch data, owned by user 1000: use `sudo`) and `data/shuffle-files`, which upstream says to back up regularly;
- `data/shuffle-apps`;
- **`.env`**, because `SHUFFLE_ENCRYPTION_MODIFIER` is in it: without that key the saved credentials in a restored database are unreadable;
- `ssl/` if you want to keep the same certificate.

```bash
dc stop
sudo tar -czf ../shuffle-backup-$(date +%F).tar.gz -C .. data .env ssl
dc start
```

Test a restore at least once before relying on it, and store the archive away from this machine: it contains secrets.

## Upgrade

Upstream's procedure is: stop, `git pull`, pull the images, start. **Upstream does not update your apps**: after an upgrade, go to `/apps` and use the two buttons at the top right (reload apps locally, and download from GitHub).

1. Back up (see above).
2. `dc down`
3. `git -C ../upstream pull`, then compare the new `upstream/.env` with your `.env` (new variables appear regularly): `diff <(sed 's/=.*//' ../upstream/.env | sort) <(sed 's/=.*//' ../.env | sort)`
4. `dc pull && dc up -d`
5. Record the new commit and the image digests in the table below.

## Known limitations

- **Not scalable and not highly available.** Upstream states that this default setup is an introduction environment, and recommends two or more servers for production.
- **Shared-host risk.** Shuffle is memory-hungry, and sharing a machine is an accepted risk here: see [Resources and swap](#resources-and-swap).
- **The Docker socket is mounted in the backend and in Orborus** (verify with the `grep` of step 4.1), and Orborus may run with its default seccomp filter disabled (`seccomp:unconfined`). Whoever can create or edit workflows can, in practice, start containers on the host, which is **equivalent to administrator access to the machine**. Keep Shuffle private, give accounts only to people you trust, and do not run it on a machine you cannot afford to lose control of. Upstream mentions a Docker socket proxy, but it is commented out and is itself privileged.
- **`SHUFFLE_SKIPSSL_VERIFY=true`**: Shuffle does not verify the certificates of the services it calls. Upstream describes a more careful option: mount a folder of CA certificates into Orborus (`./certs:/certs`), which are then added to the trusted roots.
- **Self-signed certificate.** It encrypts the traffic but no authority vouches for the server; renewal is manual (one year), and the certificate is tied to the addresses listed when it was created. Container-to-container traffic is not encrypted.
- **The first visitor becomes administrator.** There is no default account: create yours before any network exposure.
- **Network exposure is not firewalled by this setup.** Restricting who can connect is up to the network and the host firewall.
- **`latest` images.** The versions move over time, record the digests. Upstream stopped supporting older versions after 31 January 2026, and from v2.1.1 enforces the differences between the open source and the enterprise editions: check what your edition includes before building on a feature.
- **Mode of Orborus.** Some upstream compose versions set `SHUFFLE_SWARM_CONFIG=run` (Docker Swarm mode) for Orborus. How it behaves on a Docker that is not in Swarm mode has not been checked: read `docker logs shuffle-orborus` at the first workflow run.
- **Backend port closed.** We do not publish the backend (upstream publishes it "for debugging", and says it is normally reached through the frontend). Whether workers always reach it by its container name has to be confirmed by the first test workflow.
- **Apps and images come from the Internet** (GitHub, registries) at first start: an air-gapped machine needs upstream's offline procedure.

## Troubleshooting

| Symptom | Check |
|---|---|
| Browser warns "connection not private" | Expected without a trusted authority, see [About the certificate](#about-the-certificate) |
| Name mismatch error (`curl`: "no alternative certificate subject name matches") | The address you typed is not in the certificate: `openssl x509 -in ssl/shuffle.crt -noout -ext subjectAltName`, then regenerate with the address added |
| `bind source path does not exist` on `dc config` / `dc up` | `ssl/shuffle.crt`, `ssl/shuffle.key` or `nginx/shuffle.conf` is missing, or the folders are not **next to** `upstream/`: `ls -l ../ssl ../nginx` from `upstream/` |
| `shuffle-tls` restarts, logs mention `cannot load certificate` | The certificate and the key do not match, or a file is empty: regenerate both together (step 3.3) |
| `shuffle-tls` logs mention `host not found in upstream "shuffle-frontend"` | The frontend is not running: `dc ps frontend`, `dc logs frontend`, then `dc restart shuffle-tls` |
| `ERR_EMPTY_RESPONSE` or `curl` prints nothing | `dc logs shuffle-tls`; check that the frontend is `Up` |
| The served fingerprint differs from `ssl/shuffle.crt` | `-f ../docker-compose.local.yml` must be the **last** `-f` of `dc` |
| `port is already allocated` | `ss -tlnp \| grep ':3443\b'`, or change `SHUFFLE_TLS_PORT` in `.env` |
| `cannot assign requested address` on `up` | `SHUFFLE_BIND_IP` is not an address of this machine (typo, interface down, or the address changed) |
| OpenSearch keeps restarting | `dc logs opensearch`. Check `sysctl vm.max_map_count` (262144), the owner of `data/shuffle-database` (`ls -ln data`), the free memory (`free -h`) |
| OpenSearch refuses to start and mentions the password | The password does not meet its complexity rules: set a stronger one in **both** variables, empty `data/shuffle-database`, start again |
| `permission denied` on `data/shuffle-database` | `sudo chown -R 1000:1000 data/shuffle-database` |
| Backend cannot log in to OpenSearch (authentication errors) | The password in `.env` is not the one OpenSearch initialised with (changed after the first start). Restore the old value, or wipe `data/shuffle-database` (**loses all data**) |
| The apps list stays empty | The backend is still downloading and building apps: wait, then `dc logs backend`. Check the outbound domains listed in the prerequisites and, behind a proxy, `HTTP_PROXY` / `HTTPS_PROXY` in `.env` |
| Workflow executions stay queued or never start | `dc logs orborus` and `docker logs shuffle-orborus`. Look for an error about the Docker client version ("client version too new / too old": upstream has a troubleshooting entry for it, the fix is the `DOCKER_API_VERSION` value in `.env`), for the Swarm mode, or for a worker that cannot reach the backend |
| Workers cannot reach the backend | Only if the logs prove it: set `OUTER_HOSTNAME` to the address of the machine **and** publish port 5001 on that address only (add `127.0.0.1`-style `ports:` for `backend` in the override). This reopens an upstream "debug" port, so use it as a last resort |
| Saved app credentials are lost after a rebuild | `SHUFFLE_ENCRYPTION_MODIFIER` was empty or changed: restore the original value from your backup, or re-enter the credentials |
| `.env` change has no effect | Recreate the containers: `dc up -d`. A variable set in a service's `environment:` in the compose file wins over the same variable in `env_file` |
| Ports published on `0.0.0.0`, or more than one published port | The `-f ../docker-compose.local.yml` flag is missing or not last, or Compose is older than 2.24 |
| Everything becomes slow | See [Resources and swap](#resources-and-swap): `vmstat 1 5`, `docker stats --no-stream` |

## Deployed version

| Date | Upstream commit | Image digests (frontend, backend, orborus, opensearch) | TLS proxy image | Bind address | Certificate expiry | Host |
|---|---|---|---|---|---|---|
| | | | | | | |
