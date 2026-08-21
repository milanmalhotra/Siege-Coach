import { useEffect, useMemo, useRef, useState } from 'react'
import { applyTheme, getInitialTheme } from './utils/theme.js'
import { postAsk, getAppConfig, getBootstrapStatus, postReingest } from './utils/api.js'
import { renderAnswer, buildHistory } from './utils/chatLogic.js'
import WelcomeCard from './components/WelcomeCard.jsx'
import InviteCodeCard from './components/InviteCodeCard.jsx'
import FirstRunGate from './components/FirstRunGate.jsx'
import TopBar from './components/TopBar.jsx'
import CenteredPrompt from './components/CenteredPrompt.jsx'
import ChatColumn from './components/ChatColumn.jsx'
import VizPanel from './components/VizPanel.jsx'
import { findLatestVizSpec } from './utils/vizspec.js'
import { isExampleProfile, needsInviteCode } from './utils/exampleProfile.js'
import { isBootstrapping, isBootstrapError, nextBootstrapPoll, shouldReingestAfterRestore } from './utils/bootstrapStatus.js'
import './styles/app.css'

function loadProfile() {
  try {
    return JSON.parse(localStorage.getItem('sc-profile'))
  } catch {
    return null
  }
}

export default function App() {
  const [profile, setProfile] = useState(loadProfile)
  // main.jsx applies the theme to document.documentElement before mounting App (avoids a
  // flash of the wrong theme); read that already-established value back instead of
  // independently re-deriving it from localStorage, so there's a single initializer, not two
  // that could drift out of agreement if either init path changes.
  const [theme, setTheme] = useState(
    () => document.documentElement.dataset.theme || getInitialTheme(localStorage.getItem('sc-theme'))
  )
  const [messages, setMessages] = useState([])
  // First-run gates, checked in order before any other view renders. Both start as null,
  // which is treated as "unknown, hold" -- never as "no gate" -- so a returning user with a
  // stored profile cannot land in chat while the desktop build's seed restore is still
  // TRUNCATE-ing tables underneath them. The continue/settle/give-up decision is
  // nextBootstrapPoll() (bootstrapStatus.js), a tested pure function like pollState.js.
  const [bootstrap, setBootstrap] = useState(null)
  // Desktop builds gate everything behind an invite code until one is stored; showInvite is
  // the explicit "change code" path from the top bar. appConfig null = still loading;
  // {unreachable: true} = the backend never answered, so no gate but keep the affordance.
  const [appConfig, setAppConfig] = useState(null)
  const [showInvite, setShowInvite] = useState(false)

  useEffect(() => {
    let cancelled = false
    let timeoutId
    let failureCount = 0
    async function poll() {
      let outcome
      try {
        outcome = { type: 'success', status: await getBootstrapStatus() }
      } catch {
        outcome = { type: 'failure' }
      }
      if (cancelled) return
      if (outcome.type === 'success') setBootstrap(outcome.status)
      const decision = nextBootstrapPoll(failureCount, outcome)
      failureCount = decision.failureCount
      if (decision.action === 'continue') {
        timeoutId = setTimeout(poll, 1000)
      } else if (decision.action === 'unreachable') {
        // The backend never answered; proceed rather than dead-end (dev without a server up,
        // or a crashed sidecar). The ask/setup paths report unreachability with their own
        // messages, so holding the gate here would only hide the real error.
        setBootstrap({ state: 'unreachable' })
      }
    }
    poll()
    return () => {
      cancelled = true
      clearTimeout(timeoutId)
    }
  }, [])

  // A restore that replaced data TRUNCATEd the replay tables, so this tester's ingested
  // matches are gone. The .rec files are untouched and ingestion is idempotent, so run it
  // again rather than making them walk the welcome card a second time. The ref keeps it to one
  // attempt: bootstrap settles on 'done' and stays there, so the effect re-runs on any later
  // profile change. A failure is left alone -- re-running setup by hand still works.
  const reingested = useRef(false)
  useEffect(() => {
    if (reingested.current || !shouldReingestAfterRestore(bootstrap, profile)) return
    reingested.current = true
    postReingest(profile.replayDir).catch(() => {})
  }, [bootstrap, profile])

  // The config decides the invite gate, so it must settle before the gate decision is made;
  // a few retries paper over a backend that is a second behind its own port file.
  useEffect(() => {
    let cancelled = false
    let timeoutId
    let attempts = 0
    async function fetchConfig() {
      try {
        const config = await getAppConfig()
        if (!cancelled) setAppConfig(config)
      } catch {
        attempts += 1
        if (cancelled) return
        if (attempts < 5) timeoutId = setTimeout(fetchConfig, 1000)
        else setAppConfig({ proxy: false, invite_code_set: false, unreachable: true })
      }
    }
    fetchConfig()
    return () => {
      cancelled = true
      clearTimeout(timeoutId)
    }
  }, [])
  const [loading, setLoading] = useState(false)
  const nextMessageId = useRef(0)
  // findLatestVizSpec builds a fresh object every call -- memoized on messages so its identity
  // stays stable across unrelated re-renders (e.g. toggling theme), which VizPanel relies on
  // (spec !== prevSpec) to know a genuinely new question was asked and close any open replay.
  const spec = useMemo(() => findLatestVizSpec(messages), [messages])

  function handleStarted(p) {
    localStorage.setItem('sc-profile', JSON.stringify(p))
    setProfile(p)
  }

  function toggleTheme() {
    const next = theme === 'dark' ? 'light' : 'dark'
    applyTheme(next)
    setTheme(next)
  }

  async function submitQuestion(question) {
    if (loading) return
    setLoading(true)
    const id = ++nextMessageId.current
    setMessages((prev) => [...prev, { id, question, answer: null, result: null }])
    const history = buildHistory(messages)
    let answer, result
    try {
      result = await postAsk(question, history, profile.gamertag)
      answer = renderAnswer(result)
    } catch (err) {
      result = null
      answer = `Request failed: ${err.message}`
    }
    // Patch by id, not position -- the placeholder this turn added isn't guaranteed to still
    // be the last element (e.g. a future retry/second submit path), so a positional write
    // could silently overwrite the wrong turn.
    setMessages((prev) => prev.map((m) => (m.id === id ? { ...m, answer, result } : m)))
    setLoading(false)
  }

  function handleBrandClick() {
    // Deliberately doesn't clear localStorage's stored profile -- only leaves the chat view.
    // WelcomeCard below prefills from that stored profile, so "back to setup" doesn't also
    // force re-typing the gamertag/replay folder on every misclick.
    setProfile(null)
    setMessages([])
  }

  // Gate order: hold while either signal is unknown, then the seed restore (progress or its
  // failure state), then the invite code, then normal flow. Every branch above the welcome
  // card also protects the chat view: a stored profile skips WelcomeCard but not these.
  if (bootstrap === null || appConfig === null || isBootstrapping(bootstrap) || isBootstrapError(bootstrap)) {
    return <FirstRunGate status={bootstrap} />
  }
  if (needsInviteCode(appConfig)) {
    return <InviteCodeCard onDone={() => setAppConfig((c) => ({ ...c, invite_code_set: true }))} />
  }
  if (showInvite) {
    return <InviteCodeCard onDone={() => setShowInvite(false)} onCancel={() => setShowInvite(false)} />
  }
  if (!profile) {
    return <WelcomeCard defaults={loadProfile()} onStarted={handleStarted} />
  }

  return (
    <div className="app-shell">
      <TopBar
        theme={theme}
        onToggleTheme={toggleTheme}
        onBrandClick={handleBrandClick}
        example={isExampleProfile(profile)}
        onChangeInviteCode={appConfig?.proxy || appConfig?.unreachable ? () => setShowInvite(true) : null}
      />
      <main className="app-main">
        {messages.length === 0 ? (
          <CenteredPrompt gamertag={profile.gamertag} onSubmit={submitQuestion} />
        ) : (
          <div className="split-body">
            <ChatColumn messages={messages} loading={loading} onSubmit={submitQuestion} />
            <aside className="viz-panel"><VizPanel spec={spec} onAsk={submitQuestion} /></aside>
          </div>
        )}
      </main>
    </div>
  )
}
