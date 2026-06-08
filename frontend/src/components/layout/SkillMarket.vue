<!--
  组件: SkillMarket.vue
  
  功能描述: 技能市场与 MCP 管理。
  支持查看已加载的语义化技能 (SKILL.md) 与 MCP Server 状态。
-->
<script setup>
import { ref, onMounted } from 'vue'
import { fetchSkillList, reloadSkills, fetchMcpStatus } from '../../api/agent'
import { Cpu, Connection, Refresh, CircleCheck, Warning } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'

const skills = ref([])
const mcpServers = ref([])
const loading = ref(false)
// P1-修复: 区分 error / empty,后端 503 时不再显示"请放入 SKILL.md"误导用户
const loadError = ref(false)
const errorMessage = ref('')
const mcpEmptyText = ref('暂无 MCP 服务器')

const loadData = async () => {
  loading.value = true
  loadError.value = false
  errorMessage.value = ''
  try {
    const [skillList, mcpList] = await Promise.all([
      fetchSkillList(),
      fetchMcpStatus()
    ])
    skills.value = skillList
    // P0-F4: 兼容 fetchMcpStatus() 返回 { servers: [...] } 的对象,
    // 旧版直接把对象赋给数组导致 el-table 渲染空
    mcpServers.value = Array.isArray(mcpList) ? mcpList : (mcpList?.servers || [])
  } catch (err) {
    loadError.value = true
    errorMessage.value = err?.message || '加载技能数据失败'
    ElMessage.error('加载技能数据失败')
  } finally {
    loading.value = false
  }
}

const handleReload = async () => {
  loading.value = true
  try {
    await reloadSkills()
    await loadData()
    ElMessage.success('重载成功')
  } catch (err) {
    ElMessage.error('重载失败')
  } finally {
    loading.value = false
  }
}

onMounted(loadData)
</script>

<template>
  <div class="skill-market" :class="{ 'is-loading': loading }">
    <div class="market-header">
      <div class="title-row">
        <h3>技能仓库</h3>
        <el-button :icon="Refresh" circle @click="handleReload" />
      </div>
      <p class="subtitle">管理 data/skills 目录下的动态技能包与 MCP 服务器</p>
    </div>

    <!-- 语义化技能 (SKILL.md) -->
    <section class="skill-section">
      <h4 class="section-label"><el-icon><Cpu /></el-icon> 语义化技能 (Semantic Skills)</h4>
      <div class="skill-grid">
        <el-card 
          v-for="skill in skills" 
          :key="skill.id" 
          class="skill-card"
          shadow="hover"
        >
          <div class="card-title">
            <span class="skill-name">{{ skill.name }}</span>
            <el-tag size="small" :type="skill.active ? 'success' : 'info'">
              {{ skill.active ? '已激活' : '非活动' }}
            </el-tag>
          </div>
          <p class="skill-desc">{{ skill.description }}</p>
          <div class="skill-meta">
            <code>id: {{ skill.id }}</code>
          </div>
        </el-card>
        <div v-if="loadError" class="empty-tip error-tip">
          ⚠️ 加载失败:{{ errorMessage }}。后端服务可能未启动或接口异常。
        </div>
        <div v-else-if="skills.length === 0" class="empty-tip">
          请将带有 SKILL.md 的技能文件夹放入 data/skills
        </div>
      </div>
    </section>

    <!-- MCP 状态 -->
    <section class="skill-section">
      <h4 class="section-label"><el-icon><Connection /></el-icon> MCP 基础设施</h4>
      <el-table :data="mcpServers" style="width: 100%" border size="small" :empty-text="mcpEmptyText">
        <el-table-column prop="name" label="服务器名称" width="120" />
        <el-table-column label="状态" width="100">
          <template v-slot="slotProps">
            <el-tag v-if="slotProps && slotProps.row" :type="slotProps.row.connected ? 'success' : 'danger'" size="small">
              {{ slotProps.row.connected ? '已连接' : '异常' }}
            </el-tag>
            <span v-else>—</span>
          </template>
        </el-table-column>
        <el-table-column prop="tool_count" label="映射工具数" width="100" />
        <el-table-column prop="command" label="启动命令" />
      </el-table>
    </section>

    <div class="footer-note">
      <el-alert
        title="提示"
        description="所有放在 data/skills 并在 SKILL.md 中正确定义元数据的技能都会在此自动列出并注入 Agent 的系统指令集。"
        type="info"
        show-icon
        :closable="false"
      />
    </div>
  </div>
</template>

<style scoped>
.skill-market {
  padding: 10px;
}

.market-header {
  margin-bottom: 24px;
}

.title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.market-header h3 {
  margin: 0;
  font-size: 1.25rem;
  font-weight: 700;
}

.subtitle {
  font-size: 0.85rem;
  color: var(--text-tertiary);
  margin-top: 4px;
}

.skill-section {
  margin-bottom: 30px;
}

.section-label {
  font-size: 0.95rem;
  font-weight: 600;
  margin-bottom: 16px;
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-primary);
}

.skill-grid {
  display: grid;
  /* P2-修复: 4K 屏一行挤 6+ 卡片,空隙可读性下降。
     用 max-width: 1fr 限制每列最小最大 220px,大屏自动换行。 */
  grid-template-columns: repeat(auto-fill, minmax(180px, 220px));
  gap: 12px;
}

.skill-card {
  border-radius: var(--radius-md);
  min-height: 140px;
  height: auto;
  display: flex;
  flex-direction: column;
  transition: box-shadow 0.2s ease, transform 0.2s ease;
}

.skill-card:hover {
  box-shadow: var(--shadow-sm);
  transform: translateY(-1px);
}

.card-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.skill-name {
  font-weight: 700;
  font-size: 0.9rem;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.skill-desc {
  font-size: 0.75rem;
  color: var(--text-secondary);
  line-height: 1.4;
  height: 3em;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

.skill-meta {
  margin-top: auto;
  font-size: 10px;
  color: var(--text-tertiary);
}

.empty-tip {
  grid-column: 1 / -1;
  text-align: center;
  padding: 40px;
  background: var(--bg-primary);
  border: 1px dashed var(--border-color);
  border-radius: 8px;
  color: var(--text-tertiary);
}

.error-tip {
  color: var(--brand-danger) !important;
  border-color: rgba(255, 59, 48, 0.3) !important;
  background: var(--danger-bg) !important;
}

.skill-market.is-loading {
  opacity: 0.6;
  pointer-events: none;
  transition: opacity 0.18s ease;
}

.footer-note {
  margin-top: 20px;
}
</style>
