/**
 * P2-AAA1: 示例 composable。
 * 把 ref 包装为防抖版,常用于搜索框 / 输入联想。
 * P0-修复: 组件卸载时自动清理 pending timer,避免 setTimeout 触发
 * 一个已卸载组件的 ref(导致 Vue warning + 内存泄漏)。
 */
import { customRef, getCurrentInstance, onBeforeUnmount } from 'vue'

export function useDebouncedRef(value, delayMs = 300) {
  let timer = null
  const ref = customRef((track, trigger) => ({
    get() {
      track()
      return value
    },
    set(newValue) {
      if (timer) clearTimeout(timer)
      timer = setTimeout(() => {
        value = newValue
        trigger()
      }, delayMs)
    },
  }))

  // 仅在 setup() 上下文里注册清理(被 .vue <script setup> 顶层调用时)
  // 避免在普通 JS 函数调用时报 "getCurrentInstance is null"
  const inst = getCurrentInstance()
  if (inst) {
    onBeforeUnmount(() => {
      if (timer) {
        clearTimeout(timer)
        timer = null
      }
    })
  }

  return ref
}
