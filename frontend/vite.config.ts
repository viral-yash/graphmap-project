import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const CONTROL_PLANE_URL = process.env.VITE_CONTROL_PLANE_URL || 'http://localhost:8080';
const INTELLIGENCE_API_URL = process.env.VITE_INTELLIGENCE_API_URL || 'http://localhost:8000';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // Allow Cloudflare Quick Tunnel (*.trycloudflare.com) without opening arbitrary Host headers
    allowedHosts: ['.trycloudflare.com'],
    proxy: {
      // Java Control Plane (:8080): Auth, Workspaces, Projects CRUD, Connections, Audit
      '^/api/v1/auth(/|$)': CONTROL_PLANE_URL,
      '^/api/v1/workspaces(/|$)': CONTROL_PLANE_URL,
      '^/api/v1/projects/?$': CONTROL_PLANE_URL,
      '^/api/v1/projects/[^/]+/connections/?$': CONTROL_PLANE_URL,
      '^/api/v1/audit-events(/|$)': CONTROL_PLANE_URL,
      '/cp-health': {
        target: CONTROL_PLANE_URL,
        rewrite: (p) => p.replace(/^\/cp-health/, '/health'),
      },
      // Python Intelligence API & MCP (:8000): Scans, Graph, Search, Impact, Summary, MCP
      '/api': INTELLIGENCE_API_URL,
      '/mcp': INTELLIGENCE_API_URL,
      '/health': INTELLIGENCE_API_URL,
    },
  },
});
