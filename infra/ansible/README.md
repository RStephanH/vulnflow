# Ansible Deployment

Deploys DefectDojo with Docker Compose, served over HTTPS with a self-signed certificate.

## What the playbook does

1. Installs Docker CE if needed (`rstephanh.vm_provisioner.docker`).
2. Clones DefectDojo at a pinned tag.
3. Generates secrets and a certificate on the first run.
4. Starts the stack and checks the served certificate.

## Requirements

- Control machine: Ansible (tested with `ansible-core` 2.21)
- Target: Ubuntu, SSH access, sudo, about 4 GB of RAM
- A fixed IP address for the target

## Quick Start

```bash
ansible-galaxy collection install -r requirements.yml
cp inventory/hosts.yml.example inventory/hosts.yml   # then edit it
ansible-playbook playbooks/defectdojo.yml -K
ansible-playbook playbooks/defectdojo.yml --tags admin_password -K
```

Open `https://<name-or-ip>:8443`, log in as `admin` and change the password.

## Variables

Set them in `inventory/group_vars/vulnflow_servers.yml`.

| Variable | Purpose | Default |
| --- | --- | --- |
| `defectdojo_version` | Upstream tag to deploy | `3.5.400` |
| `defectdojo_bind_ip` | Listening address, never `0.0.0.0` | `127.0.0.1` |
| `defectdojo_tls_port` | HTTPS port | `8443` |
| `defectdojo_domain` | Optional host name | empty |
| `defectdojo_extra_sans` | Extra names in the certificate | `[]` |
| `defectdojo_csrf_trusted_origins` | Origins allowed to submit forms | derived from the name or IP |

A host name must resolve on the client, for example through `/etc/hosts`:

```text
192.168.122.10 dojo.vulnflow.internal
```

## Security Notes

- The certificate is self-signed: it encrypts traffic, but no authority vouches for the server.
- Secrets are generated once in `/opt/vulnflow/defectdojo/.env`. Back it up: its AES key protects stored credentials.
- The real inventory is git-ignored.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| "Connection refused" in the browser | Add port `8443` to the URL |
| "CSRF verification failed" | Set `defectdojo_domain` to the name you type |
| Certificate does not list a new name | Delete `ssl/nginx.crt`, run the playbook, restart nginx |
| Download fails on an unstable network | Run the playbook again |

## Status

| Check | Result |
| --- | --- |
| Deployment on Ubuntu | Tested |
| Login by IP and by host name | Tested |
| Second full run with `changed=0` | To verify |
| Services back after a reboot | To verify |
