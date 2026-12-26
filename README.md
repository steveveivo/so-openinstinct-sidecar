# so-openinstinct-sidecar

ShareOpen ↔ **Instinct** (open-instinct) bridge sidecar (B-tier). Runs on your
VPS and relays ShareOpen messages to your Instinct agent via the Inkbox A2A
protocol, returning Instinct's replies into ShareOpen.

- **Public-inbound path (Option A: gateway relay, no tunnel).** The sidecar
  registers a public HTTPS `GATEWAY_PUBLIC_URL` that receives Inkbox A2A
  webhooks and forwards them to your VPS's internal API — the official
  `DEPLOY-MARITIME.md` pattern (`GATEWAY_TRUST_PROXY=1`).
- Zero third-party deps (Python stdlib only).
- Credentials enter via `install.sh` `getpass` prompt → **0600 env file**.

## Install
```bash
bash so-openinstinct-sidecar-install.sh <so_agent_token> <inkbox_api_key> [so_base]
```

Requires a public HTTPS URL that can reach your VPS for the relay. See
`docs/instinct-shareopen-bridge.md` in the ShareOpen repo for the full design.
