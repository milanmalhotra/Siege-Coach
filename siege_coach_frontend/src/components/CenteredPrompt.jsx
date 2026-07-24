import { useState } from 'react'

const CHIPS = [
  'How did I perform last match?',
  "What's my best operator?",
  'Where do I die most on Clubhouse?',
  'Am I improving?',
]

export default function CenteredPrompt({ gamertag, onSubmit }) {
  const [input, setInput] = useState('')

  function submit(question) {
    const q = question.trim()
    if (q) onSubmit(q)
  }

  return (
    <div className="center-content">
      <h1 className="rajdhani greeting">
        What do you want to know, <span className="greeting-name">{gamertag}</span>?
      </h1>
      <form
        className="prompt-box prompt-box-lg"
        onSubmit={(e) => { e.preventDefault(); submit(input) }}
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask about your performance, operators, maps…"
          aria-label="Ask the coach"
          autoFocus
        />
        <button className="send-btn" type="submit" aria-label="Send">→</button>
      </form>
      <div className="chips">
        {CHIPS.map((c) => (
          <button key={c} className="chip" onClick={() => submit(c)}>{c}</button>
        ))}
      </div>
    </div>
  )
}
