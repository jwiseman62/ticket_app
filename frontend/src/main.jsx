import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

/* Typefaces, self-hosted.
 *
 * Bundled rather than pulled from Google's CDN: the whole interface is set
 * in these, so a slow or blocked third-party request would leave the page
 * rendering in a fallback face at a different width — and on a corporate
 * network, which is exactly where an IT help desk lives, fonts.gstatic.com
 * is a plausible thing to have blocked.
 *
 * Only the weights the design actually uses are imported. Space Grotesk is
 * the variable cut, so one file covers 500–700. */
import '@fontsource-variable/space-grotesk'
import '@fontsource/ibm-plex-sans/400.css'
import '@fontsource/ibm-plex-sans/500.css'
import '@fontsource/ibm-plex-sans/600.css'
import '@fontsource/ibm-plex-sans/700.css'
import '@fontsource/ibm-plex-mono/500.css'

import App from './App.jsx'
import './styles.css'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>,
)