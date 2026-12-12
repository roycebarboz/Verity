import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  // amazon-cognito-identity-js pulls in `buffer`, which reads Node's `global`; the browser has none.
  define: { global: 'globalThis' },
  server: { port: 5173 },
})
