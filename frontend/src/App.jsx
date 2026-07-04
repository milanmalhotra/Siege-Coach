import { useState } from 'react'
import { applyTheme, getInitialTheme } from './theme.js'
import WelcomeCard from './components/WelcomeCard.jsx'
import TopBar from './components/TopBar.jsx'
import CenteredPrompt from './components/CenteredPrompt.jsx'
import './app.css'

function loadProfile() {
  try {
    return JSON.parse(localStorage.getItem('sc-profile'))
  } catch {
    return null
  }
}

export default function App() {
  const [profile, setProfile] = useState(loadProfile)
  const [theme, setTheme] = useState(getInitialTheme(localStorage.getItem('sc-theme')))
  const [messages, setMessages] = useState([])

  function handleStarted(p) {
    localStorage.setItem('sc-profile', JSON.stringify(p))
    setProfile(p)
  }

  function toggleTheme() {
    const next = theme === 'dark' ? 'light' : 'dark'
    applyTheme(next)
    setTheme(next)
  }

  function submitQuestion(question) {
    console.log('TODO Task 10:', question)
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

  return (
    <div className="app-shell">
      <TopBar theme={theme} onToggleTheme={toggleTheme} onBrandClick={handleBrandClick} />
      {messages.length === 0 ? (
        <CenteredPrompt gamertag={profile.gamertag} onSubmit={submitQuestion} />
      ) : (
        <main>split view goes here</main>
      )}
    </div>
  )
}
