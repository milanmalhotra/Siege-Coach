import { useEffect, useMemo, useRef, useState } from 'react'
import { applyTheme, getInitialTheme } from './utils/theme.js'
import { postAsk, getAppConfig } from './utils/api.js'
import { renderAnswer, buildHistory } from './utils/chatLogic.js'
import WelcomeCard from './components/WelcomeCard.jsx'
import InviteCodeCard from './components/InviteCodeCard.jsx'
import TopBar from './components/TopBar.jsx'
import CenteredPrompt from './components/CenteredPrompt.jsx'
import ChatColumn from './components/ChatColumn.jsx'
import VizPanel from './components/VizPanel.jsx'
import { findLatestVizSpec } from './utils/vizspec.js'
import { isExampleProfile, needsInviteCode } from './utils/exampleProfile.js'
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
  // Desktop builds gate everything behind an invite code until one is stored. appConfig stays
  // null (no gate) in dev or when the backend can't be reached; showInvite is the explicit
  // "change code" path from the top bar.
  const [appConfig, setAppConfig] = useState(null)
  const [showInvite, setShowInvite] = useState(false)
  useEffect(() => {
    let cancelled = false
    getAppConfig().then((c) => { if (!cancelled) setAppConfig(c) }).catch(() => {})
    return () => { cancelled = true }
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

  if (needsInviteCode(appConfig)) {
    return <InviteCodeCard onDone={() => setAppConfig({ ...appConfig, invite_code_set: true })} />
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
        onChangeInviteCode={appConfig?.proxy ? () => setShowInvite(true) : null}
      />
      <main className="app-main">
        {messages.length === 0 ? (
          <CenteredPrompt gamertag={profile.gamertag} onSubmit={submitQuestion} />
        ) : (
          <div className="split-body">
            <ChatColumn messages={messages} loading={loading} onSubmit={submitQuestion} />
            <aside className="viz-panel"><VizPanel spec={spec} /></aside>
          </div>
        )}
      </main>
    </div>
  )
}
