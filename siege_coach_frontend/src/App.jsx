import { useState } from 'react'
import { applyTheme, getInitialTheme } from './theme.js'
import { postAsk } from './api.js'
import WelcomeCard from './components/WelcomeCard.jsx'
import TopBar from './components/TopBar.jsx'
import CenteredPrompt from './components/CenteredPrompt.jsx'
import ChatColumn from './components/ChatColumn.jsx'
import VizPanel from './components/VizPanel.jsx'
import { answerToVizSpec } from './vizspec.js'
import './app.css'

function loadProfile() {
  try {
    return JSON.parse(localStorage.getItem('sc-profile'))
  } catch {
    return null
  }
}

function renderAnswer(result) {
  if (result.error) return result.error
  if ('scores' in result) return result.explanation || 'No explanation available.'
  if ('match_detail' in result) return result.explanation || 'No match details available.'
  if (result.narration) return result.narration
  return JSON.stringify(result.rows)
}

export default function App() {
  const [profile, setProfile] = useState(loadProfile)
  const [theme, setTheme] = useState(getInitialTheme(localStorage.getItem('sc-theme')))
  const [messages, setMessages] = useState([])
  const [loading, setLoading] = useState(false)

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
    setMessages((prev) => [...prev, { question, answer: null, result: null }])
    const history = messages
      .filter((m) => m.answer !== null)
      .map((m) => ({ question: m.question, answer: m.answer }))
    let answer, result
    try {
      result = await postAsk(question, history, profile.gamertag)
      answer = renderAnswer(result)
    } catch (err) {
      result = null
      answer = `Request failed: ${err.message}`
    }
    setMessages((prev) => {
      const next = [...prev]
      next[next.length - 1] = { question, answer, result }
      return next
    })
    setLoading(false)
  }

  function handleBrandClick() {
    localStorage.removeItem('sc-profile')
    setProfile(null)
    setMessages([])
  }

  if (!profile) {
    // Stored defaults still prefill the form after a sign-out/return visit.
    return <WelcomeCard defaults={loadProfile()} onStarted={handleStarted} />
  }

  const spec = [...messages]
    .reverse()
    .map((m) => (m.result ? answerToVizSpec(m.question, m.result) : null))
    .find(Boolean) ?? null

  return (
    <div className="app-shell">
      <TopBar theme={theme} onToggleTheme={toggleTheme} onBrandClick={handleBrandClick} />
      {messages.length === 0 ? (
        <CenteredPrompt gamertag={profile.gamertag} onSubmit={submitQuestion} />
      ) : (
        <div className="split-body">
          <ChatColumn messages={messages} loading={loading} onSubmit={submitQuestion} />
          <aside className="viz-panel"><VizPanel spec={spec} /></aside>
        </div>
      )}
    </div>
  )
}
