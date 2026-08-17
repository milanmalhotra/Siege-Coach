# Deploying the Siege Coach proxy (Fly.io)

The proxy (`siege_coach_proxy/`, ADR-0018) is the one hosted component of the desktop
distribution. It holds the Anthropic, Voyage and r6data keys and forwards the backend's three
call shapes behind per-tester invite codes. This is the runbook: first deploy, key rotation,
minting codes, reading usage, and updates.

## Cost and shape

One `shared-cpu-1x` machine (512 MB) that Fly stops when idle and starts on the first request
(`auto_stop_machines`, `min_machines_running = 0`), plus a 1 GB volume for the SQLite file.
Idle cost is close to zero; a busy tester day is a few cents. Cold start after idle is a
second or two, which the desktop app absorbs (its first call is `/v1/whoami` at launch).

The SQLite file is the only state: invite codes and per-code daily usage. Losing it means
re-minting codes and losing usage history, nothing else. Volumes are single-region and not
replicated; take a copy before risky operations (`fly ssh sftp get /data/proxy.sqlite`).

## First deploy

```bash
# once: install flyctl and log in
# Windows (PowerShell): iwr https://fly.io/install.ps1 -useb | iex
fly auth login

# from the repo root
fly launch --config siege_coach_proxy/fly.toml --dockerfile siege_coach_proxy/Dockerfile \
    --no-deploy --copy-config --name siege-coach-proxy --region ord
fly volumes create proxy_data --region ord --size 1 --app siege-coach-proxy

fly secrets set --app siege-coach-proxy \
    ANTHROPIC_API_KEY=... VOYAGE_API_KEY=... R6DATA_API_KEY=...

fly deploy --config siege_coach_proxy/fly.toml --dockerfile siege_coach_proxy/Dockerfile
fly status --app siege-coach-proxy
curl https://siege-coach-proxy.fly.dev/v1/health
```

Non-secret settings live in `fly.toml`'s `[env]` (`PROXY_ALLOWED_MODELS`, and later
`PROXY_MIN_APP_VERSION` for forced upgrades, `R6DATA_BASE_URL` if r6data moves again).

## Invite codes and usage

The admin CLI runs against the SQLite file, so run it inside the machine:

```bash
fly ssh console --app siege-coach-proxy -C "python -m siege_coach_proxy.admin new-code 'friend name'"
fly ssh console --app siege-coach-proxy -C "python -m siege_coach_proxy.admin list"
fly ssh console --app siege-coach-proxy -C "python -m siege_coach_proxy.admin revoke <code>"
fly ssh console --app siege-coach-proxy -C "python -m siege_coach_proxy.admin usage --days 7"
```

Defaults per code: 200,000 tokens/day and 100 r6data calls/day (`--tokens`, `--r6data` to
override). The shared r6data budget (40/min, 200/hour, 400/day on the v2 free tier) is
enforced across all codes on top of that.

## Rotating a vendor key

`fly secrets set --app siege-coach-proxy ANTHROPIC_API_KEY=...` restarts the machine with the
new value. Nothing on the desktop side changes; testers never hold vendor keys.

## Forcing an app upgrade

Set `PROXY_MIN_APP_VERSION` in `[env]` (or `fly secrets set`) to the minimum acceptable
desktop version and redeploy. Older apps get `426` and show an update prompt; builds that
report a `-dev` version are exempt.

## Updating the proxy

`fly deploy` again from the repo root. The volume persists across deploys. Roll back with
`fly releases --app siege-coach-proxy` and `fly deploy --image <previous image>`.

## Local run (for development)

```bash
export ANTHROPIC_API_KEY=... VOYAGE_API_KEY=... R6DATA_API_KEY=... PROXY_DB_PATH=./proxy.sqlite
venv/Scripts/python -m siege_coach_proxy.admin new-code local
venv/Scripts/python -m uvicorn siege_coach_proxy.app:app --port 8080
# then in another shell: PROXY_URL=http://localhost:8080 PROXY_INVITE_CODE=<code> ...
```
