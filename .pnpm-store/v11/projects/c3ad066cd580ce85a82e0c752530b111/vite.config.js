import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'LOCAL_')
  const localApiTarget = env.LOCAL_API_TARGET || 'http://127.0.0.1:8006'

  return {
    plugins: [vue()],
    server: {
      port: 3000,
      proxy: {
        '/api': {
          target: localApiTarget,
          changeOrigin: true
        },
        '/uploads': {
          target: localApiTarget,
          changeOrigin: true
        }
      }
    }
  }
})
