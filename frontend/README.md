# Vue 3 + Vite

This template should help get you started developing with Vue 3 in Vite. The template uses Vue 3 `<script setup>` SFCs, check out the [script setup docs](https://v3.vuejs.org/api/sfc-script-setup.html#sfc-script-setup) to learn more.

Learn more about IDE Support for Vue in the [Vue Docs Scaling up Guide](https://vuejs.org/guide/scaling-up/tooling.html#ide-support).

## 环境变量

复制 `.env.example` 为 `.env.local` 并按需修改。所有变量必须以 `VITE_` 开头才能被前端代码通过 `import.meta.env` 访问。

| 变量 | 说明 | 默认值 |
| --- | --- | --- |
| `VITE_LANGFUSE_HOST` | Langfuse SaaS 域名,用于把 trace_id 拼成可访问的 trace 链接 | `https://jp.cloud.langfuse.com` |
