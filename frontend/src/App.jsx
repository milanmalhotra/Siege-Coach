import { useState } from 'react'
import WelcomeCard from './components/WelcomeCard.jsx'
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

  function handleStarted(p) {
    localStorage.setItem('sc-profile', JSON.stringify(p))
    setProfile(p)
  }

  if (!profile) {
    // Stored defaults still prefill the form after a sign-out/return visit.
    return <WelcomeCard defaults={loadProfile()} onStarted={handleStarted} />
  }
  return <main>chat goes here</main>
}
