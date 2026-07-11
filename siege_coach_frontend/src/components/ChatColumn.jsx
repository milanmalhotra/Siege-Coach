import { useEffect, useRef, useState } from 'react'

export default function ChatColumn({ messages, loading, onSubmit }) {
  const [input, setInput] = useState('')
  const endRef = useRef(null)

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, loading])

  function handleSubmit(e) {
    e.preventDefault()
    const q = input.trim()
    if (!q || loading) return
    setInput('')
    onSubmit(q)
  }

  return (
    <div className="chat-column">
      <div className="messages">
        {messages.map((m, i) => (
          <div key={i} className="turn">
            <div className="msg msg-user"><div className="bubble bubble-user">{m.question}</div></div>
            {m.answer !== null && (
              <div className="msg msg-coach"><div className="bubble bubble-coach">{m.answer}</div></div>
            )}
          </div>
        ))}
        {loading && (
          <div className="msg msg-coach">
            <div className="bubble bubble-coach thinking">Coach is thinking…</div>
          </div>
        )}
        <div ref={endRef} />
      </div>
      <form className="input-wrap prompt-box" onSubmit={handleSubmit}>
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask a follow-up…"
        />
        <button className="send-btn send-btn-sm" type="submit" disabled={loading}>→</button>
      </form>
    </div>
  )
}
