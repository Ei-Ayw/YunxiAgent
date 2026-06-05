/**
 * P2-AAA1: 示例 composable。
 * 把 ref 包装为防抖版,常用于搜索框 / 输入联想。
 */
import { customRef } from 'vue'

export function useDebouncedRef(value, delayMs = 300) {
  let timer = null
  return customRef((track, trigger) => ({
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
}
