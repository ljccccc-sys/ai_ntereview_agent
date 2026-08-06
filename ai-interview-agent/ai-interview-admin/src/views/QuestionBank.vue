<template>
  <div>
    <div class="page-header">
      <h1>📚 题库管理</h1>
      <div class="actions">
        <router-link to="/question-bank/test"><button class="btn-secondary">🔍 检索测试</button></router-link>
        <router-link to="/question-bank/import"><button class="btn-secondary">📥 批量导入</button></router-link>
        <button class="btn-secondary" @click="openCoverage">覆盖矩阵</button>
        <button class="btn-secondary" @click="reindexAll">🔄 全量重建</button>
        <button class="btn-primary" @click="openCreate">+ 新增题目</button>
        <button class="btn-warning" @click="dedupScan" :disabled="dedupScanning">
          {{ dedupScanning ? '扫描中...' : '🔍 去重扫描' }}
        </button>
      </div>
    </div>

    <!-- 统计简览 -->
    <div class="stats-row" v-if="stats">
      <div class="stat-card">
        <div class="stat-num">{{ stats.total }}</div>
        <div class="stat-label">题目总数</div>
      </div>
      <div class="stat-card">
        <div class="stat-num">{{ stats.embedded }}</div>
        <div class="stat-label">已向量化</div>
      </div>
      <div class="stat-card">
        <div class="stat-num">{{ Object.keys(stats.by_category || {}).length }}</div>
        <div class="stat-label">分类数</div>
      </div>
      <div class="stat-card">
        <div class="stat-num">{{ stats.top_used?.[0]?.use_count || 0 }}</div>
        <div class="stat-label">最高使用次数</div>
      </div>
      <div class="stat-card">
        <div class="stat-num">{{ coverage?.by_review_status?.pending || 0 }}</div>
        <div class="stat-label">待审核</div>
      </div>
    </div>

    <!-- 筛选栏 -->
    <div class="card filter-bar">
      <input v-model="filter.search" placeholder="搜索题面/答案..." style="width:240px" @input="debouncedSearch" />
      <select v-model="filter.category" @change="reload">
        <option value="">全部分类</option>
        <option value="technical">技术</option>
        <option value="behavioral">行为</option>
        <option value="system_design">系统设计</option>
        <option value="project">项目</option>
      </select>
      <select v-model="filter.position_tag" @change="reload">
        <option value="">全部岗位</option>
        <option value="python_backend">Python 后端</option>
        <option value="java_backend">Java 后端</option>
        <option value="vue_frontend">Vue 前端</option>
        <option value="react_frontend">React 前端</option>
        <option value="fullstack">全栈</option>
      </select>
      <select v-model="filter.difficulty" @change="reload">
        <option value="">全部难度</option>
        <option value="easy">简单</option>
        <option value="medium">中等</option>
        <option value="hard">困难</option>
      </select>
      <select v-model="filter.is_active" @change="reload">
        <option value="">全部状态</option>
        <option value="true">启用</option>
        <option value="false">禁用</option>
      </select>
      <select v-model="filter.scope" @change="reload">
        <option value="">全部范围</option>
        <option value="position_specific">岗位专属</option>
        <option value="domain_shared">领域共享</option>
        <option value="general">全局通用</option>
      </select>
      <select v-model="filter.domain_tag" @change="reload">
        <option value="">全部领域</option>
        <option value="backend">后端</option>
        <option value="frontend">前端</option>
        <option value="ai">AI</option>
        <option value="general">通用</option>
      </select>
      <select v-model="filter.review_status" @change="reload">
        <option value="">全部审核状态</option>
        <option value="pending">待审核</option>
        <option value="approved">已批准</option>
        <option value="rejected">已拒绝</option>
      </select>
    </div>

    <div class="bulk-bar" v-if="selectedIds.length">
      <span>已选择 {{ selectedIds.length }} 道题</span>
      <button class="btn-sm btn-primary" @click="batchReview('approved')">批准共享范围</button>
      <button class="btn-sm btn-danger" @click="batchReview('rejected')">拒绝共享范围</button>
      <button class="btn-sm" @click="selectedIds = []">取消选择</button>
    </div>

    <!-- 列表 -->
    <div class="card">
      <table>
        <thead>
          <tr>
            <th style="width:38px"><input type="checkbox" :checked="allPageSelected" @change="togglePageSelection" aria-label="选择当前页" /></th>
            <th style="width:60px">ID</th>
            <th style="width:90px">分类</th>
            <th style="width:120px">主岗位</th>
            <th style="width:100px">适用范围</th>
            <th style="width:80px">审核</th>
            <th style="width:70px">难度</th>
            <th>题面</th>
            <th style="width:80px">使用次数</th>
            <th style="width:80px">向量化</th>
            <th style="width:70px">状态</th>
            <th style="width:160px">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="q in items" :key="q.id">
            <td><input type="checkbox" :value="q.id" v-model="selectedIds" :aria-label="`选择题目 ${q.id}`" /></td>
            <td>{{ q.id }}</td>
            <td>{{ q.category }}</td>
            <td>{{ q.primary_position_tag || q.position_tag }}</td>
            <td>{{ scopeLabel(q.scope) }}</td>
            <td><span :class="['badge', reviewClass(q.review_status)]">{{ reviewLabel(q.review_status) }}</span></td>
            <td><span :class="['badge', diffClass(q.difficulty)]">{{ q.difficulty }}</span></td>
            <td class="cell-question">{{ q.question }}</td>
            <td>{{ q.use_count }}</td>
            <td>
              <span v-if="q.has_embedding" class="badge badge-green">✓</span>
              <span v-else class="badge badge-yellow">!</span>
            </td>
            <td>
              <span :class="['badge', q.is_active ? 'badge-green' : 'badge-red']">
                {{ q.is_active ? '启用' : '禁用' }}
              </span>
            </td>
            <td>
              <button class="btn-sm btn-primary" @click="openEdit(q)">编辑</button>
              <button class="btn-sm" :class="q.is_active ? 'btn-danger' : 'btn-primary'" @click="toggle(q)">
                {{ q.is_active ? '禁用' : '启用' }}
              </button>
              <button class="btn-sm btn-danger" @click="del(q)">删除</button>
            </td>
          </tr>
          <tr v-if="!items.length"><td colspan="12" class="empty">暂无题目</td></tr>
        </tbody>
      </table>

      <div class="pagination" v-if="total > perPage">
        <button class="btn-sm" :disabled="page <= 1" @click="page--; reload()">上一页</button>
        <span>{{ page }} / {{ Math.ceil(total / perPage) }} (共 {{ total }} 条)</span>
        <button class="btn-sm" :disabled="page >= Math.ceil(total / perPage)" @click="page++; reload()">下一页</button>
      </div>
    </div>

    <!-- 去重扫描弹窗 -->
    <div v-if="showDedupModal" class="modal-mask" @click.self="showDedupModal = false">
      <div class="modal" style="width:800px">
        <div class="modal-header">
          <h2>🔍 去重扫描结果</h2>
          <button class="close-btn" @click="showDedupModal = false">×</button>
        </div>
        <div class="modal-body">
          <div v-if="!dedupGroups.length" style="text-align:center;padding:40px 0;color:#6b7280">
            未发现重复题目
          </div>
          <div v-else>
            <div class="dedup-summary">
              共发现 <b>{{ dedupStats?.total_groups || 0 }}</b> 组重复，
              涉及 <b>{{ dedupStats?.total_duplicate_count || 0 }}</b> 条重复题目
            </div>
            <div v-for="g in dedupGroups" :key="g.group_id" class="dedup-group">
              <div class="group-header">
                <span :class="['badge', g.match_type === 'exact' ? 'badge-blue' : 'badge-yellow']">
                  {{ g.match_type === 'exact' ? '精确匹配' : '语义相似' }}
                </span>
                <span class="group-count">{{ g.items.length }} 题</span>
              </div>
              <div v-for="item in g.items" :key="item.id"
                   :class="['dedup-item', item.id === g.keep_suggestion_id ? 'keep' : 'remove']">
                <div class="item-status">
                  <span v-if="item.id === g.keep_suggestion_id" class="tag-keep">保留</span>
                  <span v-else class="tag-remove">移除</span>
                </div>
                <div class="item-content">
                  <div class="item-title">{{ item.question }}</div>
                  <div class="item-meta">
                    <span>{{ item.category }}</span>
                    <span>{{ item.difficulty }}</span>
                    <span>使用 {{ item.use_count }} 次</span>
                    <span v-if="item.similarity !== undefined && item.similarity !== null" :style="{ color: item.similarity >= 0.95 ? '#dc2626' : '#d97706' }">
                      相似度 {{ (item.similarity * 100).toFixed(0) }}%
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn-secondary" @click="showDedupModal = false">关闭</button>
          <button v-if="dedupGroups.length" class="btn-primary" @click="executeDedup" :disabled="dedupExecuting">
            {{ dedupExecuting ? '执行中...' : '执行去重' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 创建/编辑弹窗 -->
    <div v-if="showModal" class="modal-mask" @click.self="closeModal">
      <div class="modal">
        <div class="modal-header">
          <h2>{{ editingId ? '编辑题目' : '新增题目' }}</h2>
          <button class="close-btn" @click="closeModal">×</button>
        </div>
        <div class="modal-body">
          <div class="form-row">
            <div class="form-item">
              <label>分类 *</label>
              <select v-model="form.category">
                <option value="technical">技术</option>
                <option value="behavioral">行为</option>
                <option value="system_design">系统设计</option>
                <option value="project">项目</option>
              </select>
            </div>
            <div class="form-item">
              <label>岗位标签 *</label>
              <input v-model="form.position_tag" placeholder="python_backend" />
            </div>
            <div class="form-item">
              <label>难度 *</label>
              <select v-model="form.difficulty">
                <option value="easy">简单</option>
                <option value="medium">中等</option>
                <option value="hard">困难</option>
              </select>
            </div>
          </div>
          <div class="form-row scope-row">
            <div class="form-item">
              <label>适用范围 *</label>
              <select v-model="form.scope">
                <option value="position_specific">岗位专属</option>
                <option value="domain_shared">领域共享</option>
                <option value="general">全局通用</option>
              </select>
            </div>
            <div class="form-item">
              <label>领域 *</label>
              <select v-model="form.domain_tag">
                <option value="backend">后端</option>
                <option value="frontend">前端</option>
                <option value="ai">AI</option>
                <option value="general">通用</option>
              </select>
            </div>
            <div class="form-item">
              <label>审核状态 *</label>
              <select v-model="form.review_status">
                <option value="pending">待审核</option>
                <option value="approved">已批准</option>
                <option value="rejected">已拒绝</option>
              </select>
            </div>
          </div>
          <div class="form-item">
            <label>兼容岗位（逗号分隔）</label>
            <input v-model="compatiblePositionsText" placeholder="python_backend, fullstack" />
          </div>
          <div class="form-item">
            <label>题面 *</label>
            <textarea v-model="form.question" rows="3" placeholder="请输入题目..."></textarea>
          </div>
          <div class="form-item">
            <label>参考答案 / 采分要点</label>
            <textarea v-model="form.reference_answer" rows="6" placeholder="详细的参考答案，用于 AI 评分对照（强烈建议填写）..."></textarea>
          </div>
          <div class="form-item">
            <label>关键采分点（每行一条）</label>
            <textarea v-model="keyPointsText" rows="3" placeholder="GIL 是 CPython 的全局解释器锁&#10;只能有一个线程执行 Python 字节码&#10;..."></textarea>
          </div>
          <div class="form-item">
            <label>标签（逗号分隔）</label>
            <input v-model="tagsText" placeholder="GIL, 并发, Python" />
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn-secondary" @click="closeModal">取消</button>
          <button class="btn-primary" @click="save" :disabled="saving">{{ saving ? '保存中...' : '保存' }}</button>
        </div>
      </div>
    </div>

    <div v-if="showCoverageModal" class="modal-mask" @click.self="showCoverageModal = false">
      <div class="modal coverage-modal">
        <div class="modal-header">
          <h2>题库适用性覆盖</h2>
          <button class="close-btn" @click="showCoverageModal = false">×</button>
        </div>
        <div class="modal-body">
          <div class="coverage-summary" v-if="coverage">
            <span>题目 {{ coverage.total }}</span>
            <span>待审核 {{ coverage.by_review_status?.pending || 0 }}</span>
            <span>已批准共享 {{ coverage.approved_shared || 0 }}</span>
          </div>
          <h3>岗位 / 题型 / 难度</h3>
          <div class="table-scroll">
            <table>
              <thead><tr><th>岗位</th><th>题型</th><th>难度</th><th>数量</th></tr></thead>
              <tbody>
                <tr v-for="row in coverage?.matrix || []" :key="`${row.position_tag}-${row.category}-${row.difficulty}`">
                  <td>{{ row.position_tag }}</td>
                  <td>{{ row.category }}</td>
                  <td>{{ row.difficulty }}</td>
                  <td>{{ row.count }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <h3>待审核建议预览</h3>
          <div class="suggestions">
            <div v-for="item in scopeSuggestions" :key="item.question_id" class="suggestion-row">
              <div><b>#{{ item.question_id }}</b> {{ item.question }}</div>
              <small>{{ item.primary_position_tag }} · {{ scopeLabel(item.suggested_scope) }} · {{ item.suggested_domain_tag }}</small>
            </div>
            <div v-if="!scopeSuggestions.length" class="empty">暂无待审核建议</div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn-secondary" @click="showCoverageModal = false">关闭</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, reactive, onMounted } from 'vue'
import { questionBankApi } from '../api'

const items = ref([])
const total = ref(0)
const page = ref(1)
const perPage = 20
const stats = ref(null)
const coverage = ref(null)
const scopeSuggestions = ref([])
const selectedIds = ref([])
const showCoverageModal = ref(false)
const filter = reactive({
  search: '', category: '', position_tag: '', difficulty: '', is_active: '',
  scope: '', domain_tag: '', review_status: ''
})

const showModal = ref(false)
const editingId = ref(null)
const saving = ref(false)
const form = reactive({
  category: 'technical', position_tag: '', difficulty: 'medium', question: '', reference_answer: '',
  scope: 'position_specific', domain_tag: 'backend', review_status: 'pending'
})
const keyPointsText = ref('')
const tagsText = ref('')
const compatiblePositionsText = ref('')

const dedupScanning = ref(false)
const dedupExecuting = ref(false)
const showDedupModal = ref(false)
const dedupGroups = ref([])
const dedupStats = ref(null)

let searchTimer = null
function debouncedSearch() {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => { page.value = 1; reload() }, 300)
}

function diffClass(d) {
  return { easy: 'badge-green', medium: 'badge-blue', hard: 'badge-red' }[d] || 'badge-yellow'
}

function scopeLabel(value) {
  return { position_specific: '岗位专属', domain_shared: '领域共享', general: '全局通用' }[value] || value
}

function reviewLabel(value) {
  return { pending: '待审核', approved: '已批准', rejected: '已拒绝' }[value] || value
}

function reviewClass(value) {
  return { pending: 'badge-yellow', approved: 'badge-green', rejected: 'badge-red' }[value] || 'badge-yellow'
}

const allPageSelected = computed(() => (
  items.value.length > 0 && items.value.every(item => selectedIds.value.includes(item.id))
))

function togglePageSelection(event) {
  const pageIds = items.value.map(item => item.id)
  if (event.target.checked) selectedIds.value = [...new Set([...selectedIds.value, ...pageIds])]
  else selectedIds.value = selectedIds.value.filter(id => !pageIds.includes(id))
}

async function reload() {
  try {
    const params = { page: page.value, per_page: perPage }
    if (filter.search) params.search = filter.search
    if (filter.category) params.category = filter.category
    if (filter.position_tag) params.position_tag = filter.position_tag
    if (filter.difficulty) params.difficulty = filter.difficulty
    if (filter.is_active !== '') params.is_active = filter.is_active
    if (filter.scope) params.scope = filter.scope
    if (filter.domain_tag) params.domain_tag = filter.domain_tag
    if (filter.review_status) params.review_status = filter.review_status
    const data = await questionBankApi.list(params)
    items.value = data.items
    total.value = data.total
  } catch (e) { alert(e.message) }
}

async function loadStats() {
  try { stats.value = await questionBankApi.stats() } catch (e) { console.warn(e) }
}

async function loadCoverage() {
  try { coverage.value = await questionBankApi.scopeCoverage() } catch (e) { console.warn(e) }
}

async function openCoverage() {
  try {
    const [coverageData, suggestionsData] = await Promise.all([
      questionBankApi.scopeCoverage(),
      questionBankApi.scopeSuggestions(20)
    ])
    coverage.value = coverageData
    scopeSuggestions.value = suggestionsData.items || []
    showCoverageModal.value = true
  } catch (e) { alert('覆盖数据加载失败: ' + e.message) }
}

async function batchReview(reviewStatus) {
  if (!selectedIds.value.length) return
  const action = reviewStatus === 'approved' ? '批准' : '拒绝'
  if (!confirm(`确认${action}所选 ${selectedIds.value.length} 道题的适用范围？`)) return
  try {
    await questionBankApi.batchReviewScope(selectedIds.value, reviewStatus)
    selectedIds.value = []
    await Promise.all([reload(), loadCoverage()])
  } catch (e) { alert('批量审核失败: ' + e.message) }
}

function openCreate() {
  editingId.value = null
  form.category = 'technical'; form.position_tag = ''; form.difficulty = 'medium'
  form.question = ''; form.reference_answer = ''
  form.scope = 'position_specific'; form.domain_tag = 'backend'; form.review_status = 'pending'
  keyPointsText.value = ''; tagsText.value = ''; compatiblePositionsText.value = ''
  showModal.value = true
}

function openEdit(q) {
  editingId.value = q.id
  form.category = q.category; form.position_tag = q.primary_position_tag || q.position_tag; form.difficulty = q.difficulty
  form.question = q.question; form.reference_answer = q.reference_answer || ''
  form.scope = q.scope || 'position_specific'
  form.domain_tag = q.domain_tag || 'general'
  form.review_status = q.review_status || 'pending'
  keyPointsText.value = (q.key_points || []).join('\n')
  tagsText.value = (q.tags || []).join(', ')
  compatiblePositionsText.value = (q.applicable_positions || [])
    .filter(item => item.applicability === 'compatible')
    .map(item => item.position_tag)
    .join(', ')
  showModal.value = true
}

function closeModal() { showModal.value = false }

async function save() {
  if (!form.question.trim() || !form.position_tag.trim()) {
    alert('题面和岗位标签必填'); return
  }
  saving.value = true
  try {
    const payload = {
      category: form.category,
      position_tag: form.position_tag.trim(),
      difficulty: form.difficulty,
      question: form.question.trim(),
      reference_answer: form.reference_answer.trim() || null,
      key_points: keyPointsText.value.split('\n').map(s => s.trim()).filter(Boolean),
      tags: tagsText.value.split(',').map(s => s.trim()).filter(Boolean),
      scope: form.scope,
      primary_position_tag: form.position_tag.trim(),
      domain_tag: form.scope === 'general' ? 'general' : form.domain_tag,
      review_status: form.review_status,
      applicable_positions: [
        { position_tag: form.position_tag.trim(), applicability: 'primary' },
        ...compatiblePositionsText.value.split(',')
          .map(s => s.trim())
          .filter(tag => tag && tag !== form.position_tag.trim())
          .map(position_tag => ({ position_tag, applicability: 'compatible' }))
      ]
    }
    if (editingId.value) {
      await questionBankApi.update(editingId.value, payload)
    } else {
      await questionBankApi.create(payload)
    }
    closeModal()
    await reload()
    await loadStats()
  } catch (e) { alert('保存失败: ' + e.message) }
  finally { saving.value = false }
}

async function toggle(q) {
  try {
    await questionBankApi.toggle(q.id, !q.is_active)
    q.is_active = !q.is_active
  } catch (e) { alert(e.message) }
}

async function del(q) {
  if (!confirm(`确认删除题目 #${q.id}？`)) return
  try {
    await questionBankApi.delete(q.id)
    await reload(); await loadStats()
  } catch (e) { alert(e.message) }
}

async function reindexAll() {
  if (!confirm('全量重建会重新计算所有题目的向量，耗时较长（异步），确认？')) return
  try {
    await questionBankApi.reindexAll()
    alert('全量重建任务已提交，请稍后刷新查看')
  } catch (e) { alert(e.message) }
}

async function dedupScan() {
  dedupScanning.value = true
  try {
    const result = await questionBankApi.dedupScan()
    dedupGroups.value = result.groups || []
    dedupStats.value = { total_groups: result.total_groups, total_duplicate_count: result.total_duplicate_count }
    showDedupModal.value = true
  } catch (e) { alert('扫描失败: ' + e.message) }
  finally { dedupScanning.value = false }
}

async function executeDedup() {
  if (!dedupStats.value) return
  if (!confirm(`确认执行去重？将移除 ${dedupStats.value.total_duplicate_count} 条重复题目（禁用+打标签）`)) return
  dedupExecuting.value = true
  try {
    const decisions = dedupGroups.value.map(g => ({
      keep_id: g.keep_suggestion_id,
      remove_ids: g.remove_suggestion_ids
    }))
    const result = await questionBankApi.dedupExecute(decisions)
    alert(`去重完成：处理 ${result.groups_processed} 组，移除 ${result.total_removed} 条重复题目`)
    showDedupModal.value = false
    filter.is_active = 'true'
    await reload()
    await loadStats()
  } catch (e) { alert('执行失败: ' + e.message) }
  finally { dedupExecuting.value = false }
}

onMounted(() => { reload(); loadStats(); loadCoverage() })
</script>

<style scoped>
.page-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }
.page-header h1 { font-size: 20px; }
.actions { display: flex; gap: 8px; }
.btn-secondary { background: #e5e7eb; color: #374151; padding: 8px 14px; }
.btn-secondary:hover { background: #d1d5db; }

.stats-row { display: grid; grid-template-columns: repeat(5, minmax(120px, 1fr)); gap: 16px; margin-bottom: 16px; }
.stat-card { background: white; padding: 16px 20px; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,.06); }
.stat-num { font-size: 26px; font-weight: 700; color: #4f46e5; }
.stat-label { font-size: 12px; color: #6b7280; margin-top: 4px; }

.filter-bar { display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 16px; padding: 14px 16px; }
.bulk-bar { display: flex; align-items: center; gap: 10px; background: #eef2ff; border: 1px solid #c7d2fe; padding: 10px 14px; margin-bottom: 12px; }

.cell-question { max-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.empty { text-align: center; color: #9ca3af; padding: 30px 0; }

.pagination { display: flex; align-items: center; justify-content: center; gap: 16px; padding: 16px 0 0; font-size: 13px; color: #6b7280; }

td button + button { margin-left: 4px; }

.modal-mask { position: fixed; inset: 0; background: rgba(0,0,0,.45); display: flex; align-items: center; justify-content: center; z-index: 1000; }
.modal { background: white; border-radius: 10px; width: 720px; max-width: 92vw; max-height: 90vh; display: flex; flex-direction: column; }
.modal-header { display: flex; justify-content: space-between; align-items: center; padding: 16px 20px; border-bottom: 1px solid #f3f4f6; }
.modal-header h2 { font-size: 16px; font-weight: 600; }
.close-btn { background: transparent; font-size: 22px; padding: 0 8px; color: #9ca3af; }
.modal-body { padding: 20px; overflow-y: auto; }
.modal-footer { padding: 14px 20px; border-top: 1px solid #f3f4f6; display: flex; justify-content: flex-end; gap: 8px; }

.form-row { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-bottom: 14px; }
.scope-row { margin-top: 4px; }
.form-item { margin-bottom: 14px; }
.form-item label { display: block; font-size: 13px; color: #374151; margin-bottom: 6px; font-weight: 500; }
.form-item input, .form-item select, .form-item textarea {
  width: 100%; padding: 8px 12px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 14px; outline: none; resize: vertical;
}
.form-item input:focus, .form-item textarea:focus, .form-item select:focus { border-color: #4f46e5; }

.btn-warning { background: #f59e0b; color: white; padding: 8px 14px; }
.btn-warning:hover { background: #d97706; }
.btn-warning:disabled { background: #fcd34d; cursor: not-allowed; }

.dedup-summary { background: #fef3c7; padding: 10px 14px; border-radius: 6px; margin-bottom: 16px; font-size: 14px; color: #92400e; }
.dedup-group { border: 1px solid #e5e7eb; border-radius: 8px; margin-bottom: 14px; overflow: hidden; }
.group-header { background: #f9fafb; padding: 10px 14px; display: flex; align-items: center; gap: 10px; border-bottom: 1px solid #e5e7eb; }
.group-count { font-size: 13px; color: #6b7280; }
.dedup-item { display: flex; align-items: flex-start; gap: 12px; padding: 12px 14px; border-bottom: 1px solid #f3f4f6; }
.dedup-item:last-child { border-bottom: none; }
.dedup-item.keep { background: #f0fdf4; }
.dedup-item.remove { background: #fef2f2; }
.item-status { flex-shrink: 0; padding-top: 2px; }
.tag-keep { background: #16a34a; color: white; font-size: 11px; padding: 2px 8px; border-radius: 3px; }
.tag-remove { background: #dc2626; color: white; font-size: 11px; padding: 2px 8px; border-radius: 3px; }
.item-content { flex: 1; min-width: 0; }
.item-title { font-size: 14px; color: #1f2937; margin-bottom: 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.item-meta { font-size: 12px; color: #9ca3af; display: flex; gap: 10px; }
.coverage-modal { width: 880px; }
.coverage-summary { display: flex; gap: 20px; padding: 12px 14px; background: #f9fafb; border: 1px solid #e5e7eb; margin-bottom: 18px; font-size: 13px; }
.coverage-modal h3 { font-size: 14px; margin: 18px 0 10px; }
.table-scroll { max-height: 280px; overflow: auto; border: 1px solid #e5e7eb; }
.suggestions { max-height: 240px; overflow: auto; border-top: 1px solid #e5e7eb; }
.suggestion-row { padding: 10px 4px; border-bottom: 1px solid #f3f4f6; font-size: 13px; }
.suggestion-row small { display: block; color: #6b7280; margin-top: 4px; }
@media (max-width: 900px) {
  .stats-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .form-row { grid-template-columns: 1fr; }
}
</style>
