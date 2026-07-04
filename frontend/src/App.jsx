import { useState } from 'react'

const API_URL = 'http://localhost:8000/api/ask'

function renderAnswer(result) {
  if (result.error) {
    return result.error
  }
  if ('scores' in result) {
    return result.explanation || 'No explanation available.'
  }
  if (result.narration) {
    return result.narration
  }
  return JSON.stringify(result.rows)
}

export default function App() {
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)

  async function handleSubmit(e) {
    e.preventDefault()
    const question = input.trim()
    if (!question || loading) return

    setInput('')
    setLoading(true)

    const history = messages.map((m) => ({ question: m.question, answer: m.answer }))

    try {
      const response = await fetch(API_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question, history }),
      })
      const result = await response.json()
      const answer = renderAnswer(result)
      setMessages((prev) => [...prev, { question, answer }])
    } catch (err) {
      setMessages((prev) => [...prev, { question, answer: `Request failed: ${err.message}` }])
    } finally {
      setLoading(false)
    }
  }

  return (
    <div style={{ maxWidth: 700, margin: '0 auto', padding: 16, fontFamily: 'sans-serif' }}>
      <h1>Siege Coach</h1>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        {messages.map((m, i) => (
          <div key={i}>
            <div style={{ fontWeight: 'bold' }}>You: {m.question}</div>
            <div>Coach: {m.answer}</div>
          </div>
        ))}
        {loading && <div>Coach is thinking...</div>}
      </div>
      <form onSubmit={handleSubmit} style={{ marginTop: 16, display: 'flex', gap: 8 }}>
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask a question..."
          style={{ flex: 1, padding: 8 }}
        />
        <button type="submit" disabled={loading}>Send</button>
      </form>
    </div>
  )
}
