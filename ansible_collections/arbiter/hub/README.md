# arbiter.hub

Ansible collection for Arbiter Hub lifecycle management. Replaces the bash
firstboot scripts with idempotent roles for the IdM, Hub and Agent nodes.

Roles: `common`, `idm`, `hub`, `agent`, `migrate`, `health`.

Playbooks: `install.yml`, `upgrade.yml`, `rollback.yml`, `migrate.yml`,
`health.yml`, `backup.yml`.
