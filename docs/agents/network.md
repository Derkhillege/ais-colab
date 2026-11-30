# Network access

**The egress allowlist is not controlled by this repository.** `.devcontainer/`
holds only `Dockerfile` and `devcontainer.json`, neither of which carries a
firewall, proxy or allowlist directive. The policy lives in the host sandbox or
the provisioning infrastructure.

The consequence is the useful part: **rebuilding the container cannot unblock a
host.** This was tried in November 2026 and cost a session restart —
`www.eurisportal.eu` was still unreachable afterwards. When a host is blocked,
the fix is a whitelist change outside this repo, which is a human step. Say so
and stop.

**Installed software is the opposite case**: egress is host policy, while a
missing package is image content, and only the first is beyond a rebuild's
reach. Note though that the live container is built from the developer's local
devcontainer rather than from `.devcontainer/` here, so editing the checked-in
Dockerfile declares a dependency without installing anything. Either way, both
are human steps.

## Hosts this project needs

| Host | Used by | Notes |
| --- | --- | --- |
| `www.eurisportal.eu` | EuRIS bulk export (`AWFImportData/api/ExportFile`) | Needs whitelisting. Serves the `NetworkData` zip — see [`../euris_passage_lines.md`](../euris_passage_lines.md) |
| `geo.rijkswaterstaat.nl` | `src/ais_shader/rws.py` | FIS VNDS ArcGIS MapServer layers |
| `developer.eurisportal.eu` | EuRIS API documentation | Reachable, but useless to an agent — see below |
| `github.com`, `api.github.com` | `gh`, issue tracker | Reachable |

## developer.eurisportal.eu is a dead end

Two independent reasons, both observed directly:

1. It rate-limits at roughly two requests, then goes dark for a while.
2. Its docs are a client-rendered single-page app. Every route returns an
   identical 16,260-byte shell with no content in it, so fetching
   `entities/locks-v2` yields nothing about locks.

Read [`../euris_passage_lines.md`](../euris_passage_lines.md) instead: it
records what the export actually contains, which was established by downloading
it rather than by reading the documentation.

## Before concluding a host is blocked

Distinguish a blocked host from a rate-limited one, because they look alike and
only one of them is worth asking a human about:

```bash
curl -s -o /dev/null -w '%{http_code}\n' --max-time 15 https://<host>/
```

A timeout with no response is a block. An HTTP status — any status, including
403 or 429 — means egress works and the server answered.
