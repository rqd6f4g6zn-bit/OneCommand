# OS spec fields

Part of the `spec-analyzer` skill, loaded only when the spec needs it (`skill-catalog.py read spec-analyzer/os --phase N`).

```json
{
  "app_type": "os",
  "project_name": "MyServer",
  "os_type": "server",
  "os_base": "alpine",
  "os_hostname": "myserver",
  "os_features": ["nginx", "postgresql", "ssh", "docker", "monitoring"],
  "os_packages": [],
  "os_services": ["nginx", "postgresql", "sshd"],
  "build_targets": ["os"]
}
```

### Field definitions

- `os_type`: `server` | `embedded` | `desktop` | `container`. Infer from context; default to `server`.
- `os_base`: `alpine` | `buildroot` | `debian` | `arch`. Default to `alpine` for server/container, `buildroot` for embedded, `debian` for desktop.
- `os_hostname`: derive from `project_name` (lowercase, hyphens). Default to `"myserver"`.
- `os_features`: pick from common stacks — `nginx`, `apache`, `postgresql`, `mysql`, `redis`, `ssh`, `docker`, `monitoring`, `firewall`, `vpn`, `dns`, `mail`. Infer from the prompt.
- `os_packages`: leave empty unless the user explicitly lists extra packages not covered by `os_features`.
- `os_services`: derive from `os_features` — services that should be enabled at boot (e.g. `nginx` → `nginx`, `postgresql` → `postgresql`, `ssh` → `sshd`).
- `build_targets`: always `["os"]` for OS projects.
