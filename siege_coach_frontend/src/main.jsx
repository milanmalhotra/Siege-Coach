import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App.jsx'
import './styles/theme.css'
import { getInitialTheme, applyTheme } from './utils/theme.js'

applyTheme(getInitialTheme(localStorage.getItem('sc-theme')))

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)
