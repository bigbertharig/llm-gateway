# A private note for your installation

Could another operator restore a working Gateway without searching your chat
history? Record the few details they would need.

Keep one file outside the product checkout, such as `~/gateway-ops/README.md`.
Restrict access to the people who run the installation. Gateway does not read
this file. Git is optional. If several people maintain scripts together, a
separate private repository can keep the scripts and note together.

## Starter

Copy only the lines you use and replace the examples with verified local details.

```markdown
# My installation

| Machine | Responsibility | Start or restart | Verify |
|---|---|---|---|
| Workstation | Gateway dashboard | User service or launch command | Check local health |

## Where things live

- Active profile and data directory ? paths only
- Backup location and tested restore procedure ? link
- Local scripts ? purpose and path to the maintained copy
- Other machines ? which service owns each connection or shared resource

## If the dashboard is unavailable

1. Check the local service and its health endpoint.
2. If local health passes, check the authenticated access path.
3. After recovery, verify a saved conversation and any required model connection.
```

For a default [standalone installation](GETTING_STARTED.md#install-a-standalone-manager-gateway),
check `http://127.0.0.1:18080/health` on the Gateway machine. On a second
machine, that address checks the second machine itself.

## Keep it useful

- Add a detail when it changes how you operate, verify or recover the system.
  Replace obsolete instructions when a deployment changes. Remove retired hosts.
- Link to the owning project's instructions. Keep only local choices and exceptions
  here. Reference live inventory or configuration by path instead of copying values.
- Keep credentials, pairing material, private keys, environment dumps, chat data,
  raw logs and backup contents out of the note and out of Git.
- Keep the current recovery procedure and any rollback target still in use. Leave
  past experiments and migration timelines in their original locations.
