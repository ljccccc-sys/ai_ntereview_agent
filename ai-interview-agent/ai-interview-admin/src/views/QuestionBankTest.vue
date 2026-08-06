<template>
  <div>
    <div class="page-header">
      <h1>🔍 题库检索测试</h1>
      <router-link to="/question-bank"><button class="btn-secondary">← 返回题库</button></router-link>
    </div>

    <div class="card">
      <div class="hint">
        测试输入「岗位 + 简历技能关键词」（模拟真实出题时的检索 query），看能召回什么题。
      </div>

      <div class="form-grid">
        <div class="form-item span-2">
          <label>查询文本 *</label>
          <input v-model="query" placeholder="例：python_backend 协程 异步 redis" @keyup.enter="search" />
        </div>
        <div class="form-item">
          <label>返回数量 K</label>
          <input type="number" v-model.number="k" min="1" max="50" />
        </div>
        <div class="form-item">
          <label>最低相似度</label>
          <input type="number" v-model.number="minScore" min="0" max="1" step="0.05" />
        </div>
        <div class="form-item">
          <label>岗位筛选（可选）</label>
          <input v-model="positionTag" placeholder="python_backend" />
        </div>
        <div class="form-item">
          <label>难度（可选）</label>
          <select v-model="difficulty">
            <option value="">全部</option>
            <option value="easy">简单</option>
            <option value="medium">中等</option>
            <option value="hard">困难</option>
          </select>
        </div>
        <div class="form-item">
          <label>题型（可选）</label>
          <select v-model="category">
            <option value="">全部</option>
            <option value="technical">技术题</option>
            <option value="project">项目题</option>
            <option value="system_design">系统设计</option>
            <option value="behavioral">行为题</option>
          </select>
        </div>
        <div class="form-item span-2">
          <label>检索模式</label>
          <div class="segmented" role="group" aria-label="检索模式">
            <button type="button" :class="{ active: mode === 'vector' }" @click="mode = 'vector'">向量</button>
            <button type="button" :class="{ active: mode === 'hybrid' }" @click="mode = 'hybrid'">混合</button>
          </div>
        </div>
        <div class="form-item span-2">
          <label>适用范围模式</label>
          <div class="segmented scope-segmented" role="group" aria-label="适用范围模式">
            <button type="button" :class="{ active: scopeMode === 'legacy' }" @click="scopeMode = 'legacy'">现有</button>
            <button type="button" :class="{ active: scopeMode === 'shadow' }" @click="scopeMode = 'shadow'">影子</button>
            <button type="button" :class="{ active: scopeMode === 'layered' }" @click="scopeMode = 'layered'">分层</button>
          </div>
        </div>
        <div class="form-item">
          <label>岗位领域</label>
          <select v-model="positionDomain">
            <option value="">自动推断</option>
            <option value="backend">后端</option>
            <option value="frontend">前端</option>
            <option value="ai">AI</option>
            <option value="general">通用</option>
          </select>
        </div>
      </div>

      <div class="actions">
        <button class="btn-primary" @click="search" :disabled="loading">{{ loading ? '检索中...' : '🔍 开始检索' }}</button>
      </div>
    </div>

    <div v-if="result" class="card result-card">
      <div class="result-header">
        <span>查询：<b>{{ result.query }}</b></span>
        <div class="result-meta">
          <span class="badge badge-yellow">{{ result.mode }}</span>
          <span class="badge badge-yellow">{{ result.scope_mode }}</span>
          <span class="badge badge-blue">召回 {{ result.count }} 题</span>
          <span class="version">{{ result.retrieval_version }}</span>
        </div>
      </div>

      <div v-if="!result.items.length" class="empty">没有匹配的题目，建议降低 min_score 阈值或先往题库里加题</div>

      <div v-for="(item, idx) in result.items" :key="item.id" class="result-item">
        <div class="ri-header">
          <span class="ri-rank">#{{ idx + 1 }}</span>
          <span class="ri-id">题目 ID: {{ item.id }}</span>
          <span class="badge badge-blue">{{ item.category }}</span>
          <span class="badge badge-yellow">{{ item.position_tag }}</span>
          <span class="badge badge-green">{{ tierLabel(item.selection_tier) }}</span>
          <span :class="['badge', diffClass(item.difficulty)]">{{ item.difficulty }}</span>
          <span class="ri-sim">兼容相似度 {{ (item.similarity * 100).toFixed(1) }}%</span>
        </div>
        <div class="ri-q">{{ item.question }}</div>
        <div class="score-grid">
          <span>向量 <b>{{ score(item.vector_score) }}</b><small>{{ rank(item.vector_rank) }}</small></span>
          <span>关键词 <b>{{ score(item.lexical_score) }}</b><small>{{ rank(item.lexical_rank) }}</small></span>
          <span>RRF <b>{{ score(item.rrf_score, 6) }}</b></span>
          <span>最终 <b>{{ score(item.final_score, 6) }}</b></span>
          <span class="reasons">{{ reasonText(item.match_reasons) }}</span>
        </div>
        <details v-if="item.reference_answer">
          <summary>参考答案</summary>
          <div class="ri-ref">{{ item.reference_answer }}</div>
        </details>
      </div>

      <div v-if="result.shadow" class="shadow-results">
        <div class="shadow-header">
          <b>影子结果</b>
          <span>候选 {{ result.shadow.count }}</span>
          <span>与正式结果重合 {{ result.shadow.overlap_count }}</span>
          <span>{{ tierSummary(result.shadow.tier_counts) }}</span>
        </div>
        <ol>
          <li v-for="item in result.shadow.items" :key="`shadow-${item.id}`">
            <span>{{ item.question }}</span>
            <small>{{ tierLabel(item.selection_tier) }} · {{ item.position_tag }}</small>
          </li>
        </ol>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { questionBankApi } from '../api'

const query = ref('python_backend 协程 异步')
const k = ref(20)
const minScore = ref(0.4)
const positionTag = ref('')
const difficulty = ref('')
const category = ref('')
const mode = ref('hybrid')
const scopeMode = ref('legacy')
const positionDomain = ref('')
const loading = ref(false)
const result = ref(null)

function diffClass(d) {
  return { easy: 'badge-green', medium: 'badge-blue', hard: 'badge-red' }[d] || 'badge-yellow'
}

function score(value, digits = 4) {
  return value === null || value === undefined ? '-' : Number(value).toFixed(digits)
}

function rank(value) {
  return value ? `#${value}` : ''
}

function reasonText(reasons = []) {
  const labels = { semantic: '语义命中', keyword: '关键词命中', recent_penalty: '近期题降权', frequency_penalty: '高频题降权' }
  return reasons.map(reason => labels[reason] || reason).join(' / ')
}

function tierLabel(value) {
  return { primary: '主岗位', compatible: '兼容岗位', domain_shared: '领域共享', general: '全局通用' }[value] || value
}

function tierSummary(counts = {}) {
  return Object.entries(counts).filter(([, count]) => count).map(([tier, count]) => `${tierLabel(tier)} ${count}`).join(' / ')
}

async function search() {
  if (!query.value.trim()) { alert('请输入查询文本'); return }
  loading.value = true
  try {
    const payload = {
      query: query.value.trim(),
      k: k.value,
      min_score: minScore.value,
      mode: mode.value,
      scope_mode: scopeMode.value
    }
    if (positionTag.value.trim()) payload.position_tag = positionTag.value.trim()
    if (scopeMode.value !== 'legacy' && !positionTag.value.trim()) {
      alert('影子或分层模式必须填写岗位标签')
      loading.value = false
      return
    }
    if (positionDomain.value) payload.position_domain = positionDomain.value
    if (difficulty.value) payload.difficulty = difficulty.value
    if (category.value) payload.category = category.value
    result.value = await questionBankApi.testRetrieve(payload)
  } catch (e) { alert(e.message) }
  finally { loading.value = false }
}
</script>

<style scoped>
.page-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }
.page-header h1 { font-size: 20px; }
.btn-secondary { background: #e5e7eb; color: #374151; padding: 8px 14px; }

.hint { background: #eff6ff; color: #1e40af; padding: 10px 14px; border-radius: 6px; margin-bottom: 16px; font-size: 13px; }
.form-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 16px; }
.form-item.span-2 { grid-column: span 2; }
.form-item label { display: block; font-size: 13px; color: #374151; margin-bottom: 6px; font-weight: 500; }
.form-item input, .form-item select { width: 100%; }
.segmented { display: inline-grid; grid-template-columns: repeat(2, 84px); border: 1px solid #d1d5db; border-radius: 6px; overflow: hidden; }
.segmented button { border: 0; border-radius: 0; background: #fff; color: #374151; padding: 8px 12px; }
.segmented button.active { background: #111827; color: #fff; }
.scope-segmented { grid-template-columns: repeat(3, 84px); }
.actions { display: flex; gap: 8px; }

.result-card { margin-top: 20px; }
.result-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; padding-bottom: 12px; border-bottom: 1px solid #f3f4f6; }
.result-meta { display: flex; align-items: center; gap: 8px; }
.version { color: #6b7280; font-size: 12px; }
.empty { text-align: center; color: #9ca3af; padding: 30px 0; }

.result-item { padding: 14px 0; border-bottom: 1px solid #f3f4f6; }
.result-item:last-child { border-bottom: none; }
.ri-header { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; font-size: 13px; }
.ri-rank { font-weight: 700; color: #4f46e5; }
.ri-id { color: #6b7280; }
.ri-sim { margin-left: auto; color: #059669; font-weight: 600; }
.ri-q { font-size: 14px; color: #111827; line-height: 1.6; margin-bottom: 6px; }
.score-grid { display: grid; grid-template-columns: repeat(4, minmax(110px, 1fr)) minmax(180px, 2fr); gap: 8px; margin: 10px 0; font-size: 12px; color: #6b7280; }
.score-grid span { padding: 7px 9px; background: #f9fafb; border: 1px solid #f3f4f6; }
.score-grid b { color: #111827; margin-left: 4px; }
.score-grid small { margin-left: 5px; color: #4f46e5; }
.score-grid .reasons { color: #374151; }
.shadow-results { margin-top: 22px; border-top: 1px solid #d1d5db; padding-top: 16px; }
.shadow-header { display: flex; flex-wrap: wrap; gap: 14px; color: #4b5563; font-size: 13px; margin-bottom: 10px; }
.shadow-results ol { margin: 0; padding-left: 24px; }
.shadow-results li { padding: 8px 0; border-bottom: 1px solid #f3f4f6; }
.shadow-results small { display: block; margin-top: 3px; color: #6b7280; }
@media (max-width: 900px) { .form-grid { grid-template-columns: 1fr 1fr; } .score-grid { grid-template-columns: 1fr 1fr; } }
details summary { cursor: pointer; color: #4f46e5; font-size: 13px; }
.ri-ref { margin-top: 8px; padding: 10px 12px; background: #f9fafb; border-radius: 6px; font-size: 13px; color: #4b5563; line-height: 1.6; white-space: pre-wrap; }
</style>
