<template>
  <div>
    <div class="page-header">
      <h1>题目反馈</h1>
    </div>

    <div class="card filter-bar">
      <select v-model="filter.status" @change="page = 1; reload()">
        <option value="">全部状态</option>
        <option value="pending">待审核</option>
        <option value="reviewed">已审核</option>
        <option value="resolved">已解决</option>
        <option value="dismissed">已驳回</option>
      </select>
    </div>

    <div class="card">
      <table>
        <thead>
          <tr>
            <th style="width:60px">ID</th>
            <th>题目</th>
            <th style="width:90px">类型</th>
            <th style="width:120px">用户</th>
            <th style="width:70px">状态</th>
            <th style="width:120px">提交时间</th>
            <th style="width:140px">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="fb in items" :key="fb.id">
            <td>{{ fb.id }}</td>
            <td class="cell-question">{{ fb.question_text }}</td>
            <td>{{ typeMap[fb.feedback_type] || fb.feedback_type }}</td>
            <td>{{ fb.user_email || fb.user_id }}</td>
            <td>
              <span :class="['badge', statusClass(fb.status)]">{{ statusMap[fb.status] || fb.status }}</span>
            </td>
            <td>{{ formatDate(fb.created_at) }}</td>
            <td>
              <button class="btn-sm btn-primary" @click="openDetail(fb)">查看</button>
              <button v-if="fb.question_bank_id" class="btn-sm btn-secondary" @click="$router.push(`/question-bank`)">题库</button>
            </td>
          </tr>
          <tr v-if="!items.length"><td colspan="7" class="empty">暂无反馈</td></tr>
        </tbody>
      </table>

      <div class="pagination" v-if="total > pageSize">
        <button class="btn-sm" :disabled="page <= 1" @click="page--; reload()">上一页</button>
        <span>{{ page }} / {{ Math.ceil(total / pageSize) }} (共 {{ total }} 条)</span>
        <button class="btn-sm" :disabled="page >= Math.ceil(total / pageSize)" @click="page++; reload()">下一页</button>
      </div>
    </div>

    <!-- 详情弹窗 -->
    <div v-if="showDetail" class="modal-mask" @click.self="showDetail = false">
      <div class="modal" style="width:600px">
        <div class="modal-header">
          <h2>反馈详情 #{{ current?.id }}</h2>
          <button class="close-btn" @click="showDetail = false">×</button>
        </div>
        <div class="modal-body">
          <div class="detail-item"><b>题目：</b>{{ current?.question_text }}</div>
          <div class="detail-item"><b>类型：</b>{{ typeMap[current?.feedback_type] }}</div>
          <div class="detail-item"><b>用户：</b>{{ current?.user_email || current?.user_id }}</div>
          <div class="detail-item"><b>意见内容：</b></div>
          <div class="content-box">{{ current?.content }}</div>
          <div class="detail-item" style="margin-top:14px"><b>审核备注</b></div>
          <textarea v-model="reviewForm.notes" rows="3" placeholder="审核备注（选填）..."></textarea>
          <div class="detail-item" v-if="current?.question_bank_id" style="margin-top:14px">
            <b>关联题库：</b>题目 #{{ current.question_bank_id }}
            <router-link :to="`/question-bank`" class="btn-sm btn-primary" style="margin-left:8px">去题库编辑</router-link>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn-secondary" @click="showDetail = false">关闭</button>
          <button class="btn-sm" style="background:#6b7280;color:white" @click="doReview('dismissed')" :disabled="reviewing">驳回</button>
          <button class="btn-sm" style="background:#f59e0b;color:white" @click="doReview('reviewed')" :disabled="reviewing">标记已审</button>
          <button class="btn-primary" @click="doReview('resolved')" :disabled="reviewing">标记已解决</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { questionFeedbackApi } from '../api'

const items = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const filter = reactive({ status: 'pending' })

const showDetail = ref(false)
const current = ref(null)
const reviewing = ref(false)
const reviewForm = reactive({ notes: '' })

const typeMap = {
  question_error: '题目有误',
  answer_error: '答案有误',
  difficulty_wrong: '难度不对',
  category_wrong: '分类不对',
  other: '其他',
}
const statusMap = { pending: '待审核', reviewed: '已审核', resolved: '已解决', dismissed: '已驳回' }

function statusClass(s) {
  return { pending: 'badge-yellow', reviewed: 'badge-blue', resolved: 'badge-green', dismissed: 'badge-red' }[s] || ''
}

function formatDate(d) { return d ? d.substring(0, 10) : '' }

async function reload() {
  try {
    const params = { page: page.value, per_page: pageSize }
    if (filter.status) params.status = filter.status
    const data = await questionFeedbackApi.list(params)
    items.value = data.items
    total.value = data.total
  } catch (e) { alert('加载失败: ' + e.message) }
}

function openDetail(fb) {
  current.value = fb
  reviewForm.notes = fb.admin_notes || ''
  showDetail.value = true
}

async function doReview(status) {
  reviewing.value = true
  try {
    await questionFeedbackApi.review(current.value.id, { status, admin_notes: reviewForm.notes || null })
    current.value.status = status
    current.value.admin_notes = reviewForm.notes
    await reload()
    showDetail.value = false
  } catch (e) { alert('操作失败: ' + e.message) }
  finally { reviewing.value = false }
}

onMounted(() => reload())
</script>

<style scoped>
.page-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }
.page-header h1 { font-size: 20px; }
.filter-bar { padding: 14px 16px; margin-bottom: 16px; display: flex; gap: 12px; }
.cell-question { max-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.empty { text-align: center; color: #9ca3af; padding: 30px 0; }
.pagination { display: flex; align-items: center; justify-content: center; gap: 16px; padding: 16px 0 0; font-size: 13px; color: #6b7280; }
.detail-item { margin-bottom: 8px; font-size: 14px; color: #374151; }
.content-box { background: #f9fafb; padding: 12px; border-radius: 6px; font-size: 14px; color: #1f2937; white-space: pre-wrap; margin-top: 4px; }
.badge-yellow { background: #fef3c7; color: #92400e; padding: 2px 8px; border-radius: 4px; font-size: 12px; font-weight: 600; }
.badge-blue { background: #dbeafe; color: #1e40af; padding: 2px 8px; border-radius: 4px; font-size: 12px; font-weight: 600; }
.badge-green { background: #d1fae5; color: #065f46; padding: 2px 8px; border-radius: 4px; font-size: 12px; font-weight: 600; }
.badge-red { background: #fee2e2; color: #991b1b; padding: 2px 8px; border-radius: 4px; font-size: 12px; font-weight: 600; }

.modal-mask { position: fixed; inset: 0; background: rgba(0,0,0,.45); display: flex; align-items: center; justify-content: center; z-index: 1000; }
.modal { background: white; border-radius: 10px; max-width: 92vw; max-height: 90vh; display: flex; flex-direction: column; }
.modal-header { display: flex; justify-content: space-between; align-items: center; padding: 16px 20px; border-bottom: 1px solid #f3f4f6; }
.modal-header h2 { font-size: 16px; font-weight: 600; }
.close-btn { background: transparent; font-size: 22px; padding: 0 8px; color: #9ca3af; border: none; cursor: pointer; }
.modal-body { padding: 20px; overflow-y: auto; }
.modal-body textarea { width: 100%; padding: 8px 12px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 14px; outline: none; resize: vertical; }
.modal-footer { padding: 14px 20px; border-top: 1px solid #f3f4f6; display: flex; justify-content: flex-end; gap: 8px; }
</style>
