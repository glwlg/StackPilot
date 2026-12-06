import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8080',
        ws: true,
      },
    },
  },
  build: {
    rollupOptions: {
      output: {
        assetFileNames: 'assets/[name]-[hash][extname]',
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined
          if (id.includes('/@xterm/')) return 'vendor-xterm'
          if (id.includes('/@codemirror/') || id.includes('/@lezer/')) return 'vendor-codemirror'
          if (id.includes('/lucide-vue-next/')) return 'vendor-icons'
          if (id.includes('/simple-icons/')) return 'vendor-brand-icons'
          if (id.includes('/vue/') || id.includes('/@vue/') || id.includes('/vue-router/') || id.includes('/pinia/') || id.includes('/axios/')) {
            return 'vendor-core'
          }
          return undefined
        },
      },
    },
  },
})
