# VulnFlow Infrastructure

Automation and installation guides for the tools used by VulnFlow.

## Tools

| Tool | Role in VulnFlow | Automation | Manual guide |
| --- | --- | --- | --- |
| DefectDojo | Centralizes and tracks findings | [Ansible](ansible/README.md) | [Installation](../defectdojo/installation/README.md) |
| MISP | Threat intelligence | Planned | [Installation](../misp/installation/README.md) |
| Shuffle | Security orchestration | Planned | [Installation](../shuffle/README.md) |

## Layout

```text
infra/
└── ansible/
    ├── inventory/     # hosts and variables
    ├── playbooks/     # one playbook per tool
    └── roles/         # one role per tool
```

The Docker role comes from the [vm-provisioner](https://github.com/RStephanH/vm-provisioner) collection.
