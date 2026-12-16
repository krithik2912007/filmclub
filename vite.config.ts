import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

const appTitle = process.env.VITE_APP_TITLE?.trim();

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    {
      name: 'html-app-title',
      transformIndexHtml(html) {
        if (!appTitle) return html;
        return html.replace(
          /<title>.*?<\/title>/,
          `<title>${appTitle} — Film Club REC | Inter-College Film Festival</title>`
        );
      },
    },
  ],
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          'vendor-motion': ['framer-motion'],
          'vendor-qr': ['qrcode', 'jsqr'],
          'vendor-icons': ['lucide-react'],
        },
      },
    },
  },
});