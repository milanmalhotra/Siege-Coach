# siege_coach_frontend — package context

React 18 + Vite chat UI. Runs two ways: the local dev pair (Vite on :5173 + uvicorn on :8000)
and inside the desktop app, where the sidecar serves the same bundle from its own loopback
port. Read the root `CLAUDE.md` first.

## What it is

Figma-designed chat interface (v3.19): welcome/scanning flow, dark and light themes, and a
split chat + visualization layout. Charts are **echarts**, via `echarts-for-react`. Fonts are
self-hosted through `@fontsource` (Inter, JetBrains Mono, Rajdhani) — no external font CDN.

No accounts. In the desktop build the app is gated by `FirstRunGate` (seed restore progress,
`/api/bootstrap-status`) and `InviteCodeCard` (`/api/app-config` + `/api/invite-code`, the
hosted proxy's invite code); "Try it with example data" starts the app as GreasyJam from the
bundled seed (`exampleProfile.js`). In dev (`PROXY_URL` unset) neither gate appears. CORS is
still locked to the localhost dev origins.

## Commands

| | |
|---|---|
| dev server | `npm run dev` |
| tests | `npm run test` (`vitest run`) |
| lint | `npm run lint` (`eslint .`) |
| build (dev pair) | `npm run build` |
| build (desktop bundle) | `npm run build:desktop` — pins `VITE_API_BASE=` (same origin) via `.env.desktop`; the Tauri `beforeBuildCommand` runs this, never plain `build` |

ESLint uses the flat config in `eslint.config.js`, with `eslint-plugin-react` and
`eslint-plugin-react-hooks`.

## Testing convention

**vitest here covers pure logic only** — extracted modules such as `pollState.js` and
`chatLogic.js`. There is deliberately no component-rendering setup: jsdom and Testing Library
are not dependencies. Don't write component tests without adding that infrastructure first and
flagging it as a change.

## Talking to the backend

The UI consumes `/api/ask`, `/api/setup`, `/api/ingest-status`, `/api/bootstrap-status`,
`/api/app-config`, `/api/invite-code`, and `/api/setup-defaults`. Every answer-payload variant
it has to handle is documented in `docs/api-contract.md`. If you change a payload shape here or
in the backend, update that doc in the same commit.
