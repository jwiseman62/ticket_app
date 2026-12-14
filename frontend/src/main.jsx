import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import './styles.css'
import './styles.fluid.css'
import './styles.motion.css'
import './styles.split.css'
import './styles.sales.css'
import './styles.platform.css'

// Service worker, status-bar colour, and the installed-app marker.
import './pwa.js'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>,
)