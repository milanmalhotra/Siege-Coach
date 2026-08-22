import { useEffect, useRef, useState } from 'react'
import SourceBadge from './SourceBadge.jsx'
import { describeSource } from '../utils/dataSource.js'

export default function ChatColumn({ messages, loading, onSubmit }) {
  const [input, setInput] = useState('')
  const endRef = useRef(null)
  const inputRef = useRef(null)

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, loading])

  useEffect(() => {
    // ChatColumn only ever mounts once (replacing CenteredPrompt after the first submit), so
    // this runs exactly at that view swap -- otherwise keyboard focus is dropped and users must
    // re-tab from the document root after every first question.
    inputRef.current?.focus()
  }, [])

  function handleSubmit(e) {
    e.preventDefault()
    const q = input.trim()
    if (!q || loading) return
    setInput('')
    onSubmit(q)
  }

  return (
    <div className="chat-column">
      <div className="messages" aria-live="polite">
        {messages.map((m) => (
          <div key={m.id} className="turn">
            <div className="msg msg-user"><div className="bubble bubble-user">{m.question}</div></div>
            {m.answer !== null && (
              <div className="msg msg-coach">
                <div className="coach-answer">
                  <div className="bubble bubble-coach">{m.answer}</div>
                  <SourceBadge source={describeSource(m.result)} />
                </div>
              </div>
            )}
          </div>
        ))}
        {loading && (
          <div className="msg msg-coach">
            <div className="bubble bubble-coach thinking" role="status">Coach is thinking…</div>
          </div>
        )}
        <div ref={endRef} />
      </div>
      <form className="input-wrap prompt-box" onSubmit={handleSubmit}>
        <input
          ref={inputRef}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask a follow-up…"
          aria-label="Ask the coach"
        />
        <button className="send-btn send-btn-sm" type="submit" disabled={loading} aria-label="Send">→</button>
      </form>
    </div>
  )
}
