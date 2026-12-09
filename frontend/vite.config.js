//Vite = 前端开发工具（构建工具 + 自带开发服务器），用来跑、编译 Vue/JS/TS 这些前端代码
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 后端地址：默认 8000，可用环境变量 VITE_API_TARGET 指定（例如后端跑在 8001 时）
const API_TARGET = process.env.VITE_API_TARGET || 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    // 编辑器写文件时会生成 .xxx.tmpdir/ 临时目录，vite 的 fs.watch 抢不到句柄会
    // 直接抛 EBUSY 把整个 dev server 崩掉。这类临时文件不用热更新，直接忽略。
    watch: {
      ignored: ['**/.*.tmpdir/**', '**/*.tmp']
    },
    // 前端开发时把 /api 请求转发到后端，避免跨域
    //凡是前端发来的以/api开头的，统统转发到后端
    proxy: {
      '/api': {
        target: API_TARGET,
        changeOrigin: true
      }
    }
  }
})
