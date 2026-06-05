# Frontend 结构

```
frontend/src/
├── api/           # 后端 HTTP 客户端封装(每个端点一个 export)
├── assets/        # 静态资源 (logo / 字体 / 全局 CSS)
├── components/    # 业务组件
│   ├── chat/      #   消息渲染相关 (MessageBubble)
│   └── layout/    #   外壳相关 (SessionSidebar, SettingsDrawer, TopBar)
├── composables/   # 跨组件复用 hooks (useDebouncedRef / useScrollLock)
├── router/        # Vue Router 配置
├── stores/        # Pinia 状态 (chatStore, userStore)
├── views/         # 页面级组件 (ChatView, LoginView)
├── App.vue
└── main.js
```

## 新增代码放哪里?

| 我要加... | 放这里 |
|----------|--------|
| 一个新页面 | `views/<Name>View.vue` |
| 跨页面通用组件 | `components/<group>/<Name>.vue` |
| 调一个后端端点 | `api/agent.js`(已有模块)或 `api/<name>.js` |
| 跨组件状态 | `stores/<name>Store.js` (defineStore) |
| 跨组件逻辑 hook | `composables/use<Name>.js` |
| 全局样式 | `assets/styles/<name>.css` |

## 约定

- 组件 `<script setup>` + scoped 样式,不要 Options API
- 状态管理用 Pinia,不要全局变量 / event bus
- 调后端走 `api/`,**禁止**直接在组件里写 fetch
- 国际化文案集中在 `assets/i18n/<lang>.js`(TODO)
