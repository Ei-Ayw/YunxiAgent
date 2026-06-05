/**
 * 模块: markdown.js
 *
 * 功能描述: 提供全局单例 MarkdownIt 实例 + DOMPurify 清洗。
 * P0-1 / P0-6: 避免在每个 MessageBubble 组件中重复构造 MarkdownIt,
 *              并在使用 v-html 之前进行 XSS 清洗。
 */
import MarkdownIt from 'markdown-it'
import DOMPurify from 'dompurify'
import hljs from 'highlight.js'

// 单例 MarkdownIt 实例
const md = new MarkdownIt({
  // P0-1: 不再直接允许任意 HTML,由 DOMPurify 在 render 后做白名单清洗
  html: false,
  linkify: true,
  typographer: true,
  highlight: (str, lang) => {
    if (lang && hljs.getLanguage(lang)) {
      try {
        return hljs.highlight(str, { language: lang }).value
      } catch (__) {}
    }
    return ''
  },
})

/**
 * 将 Markdown 文本安全地渲染为 HTML 字符串。
 * 先 markdown-it 渲染,再 DOMPurify 清洗,避免 XSS。
 *
 * @param {string} content
 * @returns {string} 安全的 HTML 字符串
 */
export const renderMarkdown = (content) => {
  if (!content) return ''
  const raw = md.render(String(content))
  return DOMPurify.sanitize(raw, {
    USE_PROFILES: { html: true },
    ADD_ATTR: ['target', 'rel'],
  })
}

export default md
