import { createApp } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'
import './styles/tokens.css'
import './styles/base.css'
import './style.css'
import './styles/theme-system.css'
import './styles/workspace-ux.css'
import './styles/precision-v3.css'

createApp(App).use(createPinia()).use(router).mount('#app')
