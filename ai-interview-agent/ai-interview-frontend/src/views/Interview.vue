<template>
  <div class="interview-page">
    <!-- 面试准备动画 -->
    <div v-if="preparing" class="prepare-overlay">
      <div class="prepare-card">
        <div class="ai-face-large">
          <svg viewBox="0 0 80 80" width="80" height="80">
            <circle cx="40" cy="40" r="38" fill="white" stroke="#4f46e5" stroke-width="2"/>
            <ellipse cx="28" cy="36" rx="5" ry="6" fill="#1e1e1e">
              <animate attributeName="ry" values="6;1;6" dur="2.5s" repeatCount="indefinite"/>
            </ellipse>
            <ellipse cx="52" cy="36" rx="5" ry="6" fill="#1e1e1e">
              <animate attributeName="ry" values="6;1;6" dur="2.5s" repeatCount="indefinite"/>
            </ellipse>
            <path d="M30 52 Q40 60 50 52" stroke="#1e1e1e" stroke-width="2" fill="none" stroke-linecap="round"/>
          </svg>
        </div>
        <h2 style="margin-top:20px;font-size:20px">面试即将开始</h2>
        <p style="color:#6b7280;margin-top:8px;font-size:14px">{{ prepareTip }}</p>
        <div class="prepare-progress">
          <div class="prepare-bar" :style="{ width: preparePercent + '%' }"></div>
        </div>
        <p style="color:#9ca3af;font-size:12px;margin-top:8px">AI 正在为你准备面试题目...</p>
      </div>
    </div>

    <!-- 顶部状态栏 -->
    <div class="interview-header" v-if="!preparing">
      <div style="display:flex;align-items:center;gap:8px">
        <svg viewBox="0 0 32 32" width="24" height="24">
          <circle cx="16" cy="16" r="15" fill="white" stroke="#4f46e5" stroke-width="1.5"/>
          <ellipse cx="11" cy="14" rx="2.5" ry="3" fill="#1e1e1e"/>
          <ellipse cx="21" cy="14" rx="2.5" ry="3" fill="#1e1e1e"/>
        </svg>
        <span>AI 面试官</span>
      </div>
      <span class="progress">第 {{ currentIndex + 1 }} / {{ totalQuestions }} 题</span>
      <router-link to="/dashboard" class="btn-secondary" style="padding:4px 12px;font-size:12px;border-radius:6px;display:inline-block">退出</router-link>
    </div>

    <!-- 聊天区域 -->
    <div class="chat-area" ref="chatArea" v-if="!preparing">
      <div v-for="(msg, i) in messages" :key="i" :class="['message', msg.role]">
        <!-- AI 头像 -->
        <div v-if="msg.role === 'interviewer'" class="avatar-col">
          <svg viewBox="0 0 40 40" width="36" height="36" class="ai-avatar">
            <circle cx="20" cy="20" r="19" fill="white" stroke="#e5e7eb" stroke-width="1"/>
            <ellipse cx="14" cy="17" rx="2.5" ry="3" fill="#1e1e1e"/>
            <ellipse cx="26" cy="17" rx="2.5" ry="3" fill="#1e1e1e"/>
          </svg>
        </div>
        <div class="bubble">
          <div class="bubble-content" v-html="renderContent(msg.content)"></div>
          <div v-if="msg.score" class="bubble-score">⭐ {{ msg.score }}/10</div>
        </div>
        <!-- 用户头像 -->
        <div v-if="msg.role === 'candidate'" class="avatar-col">
          <img v-if="userAvatar && !avatarError" :src="userAvatar" class="user-avatar" alt="me" @error="avatarError = true" />
          <div v-else class="user-avatar-placeholder">{{ userInitial }}</div>
        </div>
      </div>

      <!-- 流式输出 -->
      <div v-if="streamingText" class="message interviewer">
        <div class="avatar-col">
          <svg viewBox="0 0 40 40" width="36" height="36" class="ai-avatar thinking">
            <circle cx="20" cy="20" r="19" fill="white" stroke="#4f46e5" stroke-width="1.5"/>
            <ellipse cx="14" cy="17" rx="2.5" ry="3" fill="#1e1e1e">
              <animate attributeName="ry" values="3;1;3" dur="1.5s" repeatCount="indefinite"/>
            </ellipse>
            <ellipse cx="26" cy="17" rx="2.5" ry="3" fill="#1e1e1e">
              <animate attributeName="ry" values="3;1;3" dur="1.5s" repeatCount="indefinite"/>
            </ellipse>
          </svg>
        </div>
        <div class="bubble">
          <div class="bubble-content streaming-content" v-html="renderContent(streamingText)"></div>
          <span class="cursor-blink">▊</span>
        </div>
      </div>

      <!-- AI 思考中 -->
      <div v-if="thinking && !streamingText" class="message interviewer">
        <div class="avatar-col">
          <svg viewBox="0 0 40 40" width="36" height="36" class="ai-avatar thinking">
            <circle cx="20" cy="20" r="19" fill="white" stroke="#4f46e5" stroke-width="1.5"/>
            <ellipse cx="14" cy="17" rx="2.5" ry="3" fill="#1e1e1e">
              <animate attributeName="ry" values="3;1;3" dur="1s" repeatCount="indefinite"/>
            </ellipse>
            <ellipse cx="26" cy="17" rx="2.5" ry="3" fill="#1e1e1e">
              <animate attributeName="ry" values="3;1;3" dur="1s" repeatCount="indefinite"/>
            </ellipse>
          </svg>
        </div>
        <div class="bubble thinking-bubble">
          <span class="dot-animation">AI 思考中<span class="dots"></span></span>
        </div>
      </div>
    </div>

    <!-- 输入区域 -->
    <div class="input-area" v-if="!preparing && !finished">
      <div class="answer-input-wrap">
        <textarea v-model="answer" :maxlength="ANSWER_MAX_LENGTH" placeholder="输入你的回答..." @keydown.enter.exact.prevent="handleSubmit" @keydown.shift.enter.exact="null" :disabled="thinking" rows="3"></textarea>
        <span class="answer-count" :class="{ warning: answer.length > ANSWER_MAX_LENGTH * 0.9 }">{{ answer.length }} / {{ ANSWER_MAX_LENGTH }}</span>
      </div>
      <button class="btn-report" @click="openCurrentFeedback">质疑此题</button>
      <button class="btn-primary" @click="handleSubmit" :disabled="!answer.trim() || thinking">
        {{ thinking ? '评估中...' : '发送 (Enter)' }}
      </button>
    </div>

    <!-- 面试结束 -->
    <div class="input-area finished" v-if="!preparing && finished">
      <p>🎉 面试结束！</p>
      <router-link :to="`/interview/${interviewId}/report`" class="btn-primary" style="display:inline-block;padding:10px 24px;color:white;border-radius:8px">
        查看评估报告
      </router-link>
    </div>

    <!-- 反馈弹窗 -->
    <div v-if="showFeedbackModal" class="modal-mask" @click.self="showFeedbackModal = false">
      <div class="feedback-modal">
        <div class="modal-header">
          <h3>质疑题目</h3>
          <button class="close-btn" @click="showFeedbackModal = false">&times;</button>
        </div>
        <div class="modal-body">
          <p class="fb-question">{{ feedbackTarget?.content?.substring(0, 100) }}...</p>
          <label>问题类型</label>
          <select v-model="feedbackForm.type">
            <option value="question_error">题目有误</option>
            <option value="answer_error">答案有误</option>
            <option value="difficulty_wrong">难度不匹配</option>
            <option value="category_wrong">分类不对</option>
            <option value="other">其他</option>
          </select>
          <label style="margin-top:12px">详细意见</label>
          <textarea v-model="feedbackForm.content" rows="4" placeholder="请描述题目存在什么问题..."></textarea>
        </div>
        <div class="modal-footer">
          <button class="btn-secondary" @click="showFeedbackModal = false">取消</button>
          <button class="btn-primary" @click="submitFeedback" :disabled="feedbackSubmitting">
            {{ feedbackSubmitting ? '提交中...' : '提交反馈' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { submitAnswerStream, getMessages, submitQuestionFeedback } from '../api/interview'

const ANSWER_MAX_LENGTH = 20000

const route = useRoute()
const authStore = useAuthStore()
const interviewId = route.params.id

const messages = ref([])
const answer = ref('')
const thinking = ref(false)
const finished = ref(false)
const currentIndex = ref(0)
const totalQuestions = ref(5)
const questionsData = ref([])
const chatArea = ref(null)

// 反馈相关
const showFeedbackModal = ref(false)
const feedbackTarget = ref(null)
const feedbackSubmitting = ref(false)
const feedbackForm = reactive({ type: 'question_error', content: '' })
const streamingText = ref('')
const pendingSubmission = ref(null)

// 准备动画
const preparing = ref(true)
const preparePercent = ref(0)
const prepareTips = [
  '请做好准备，保持冷静自信 💪',
  '回答时尽量结合项目经验',
  '注意条理清晰，分点作答',
  '面试官会根据你的简历提问'
]
const prepareTip = ref(prepareTips[0])

// 用户头像
const userAvatar = computed(() => authStore.userAvatar || '')
const avatarError = ref(false)
const userInitial = computed(() => {
  const name = authStore.userName || ''
  return name.charAt(0).toUpperCase() || '👤'
})

function renderContent(text) {
  if (!text) return ''
  return text.trim().replace(/\n/g, '<br>')
}

function scrollToBottom() {
  nextTick(() => {
    if (chatArea.value) chatArea.value.scrollTop = chatArea.value.scrollHeight
  })
}

onMounted(async () => {
  // 准备动画
  let tipIdx = 0
  const tipTimer = setInterval(() => {
    tipIdx = (tipIdx + 1) % prepareTips.length
    prepareTip.value = prepareTips[tipIdx]
  }, 1500)

  const barTimer = setInterval(() => {
    if (preparePercent.value < 90) preparePercent.value += 2
  }, 100)

  try {
    const data = await getMessages(interviewId)
    const msgList = Array.isArray(data) ? data : (data.items || [])
    messages.value = msgList.map(m => ({
      role: m.role, content: m.content, score: m.score, feedback: m.feedback,
      evaluation_details: m.evaluation_details,
    }))
    if (!Array.isArray(data)) {
      totalQuestions.value = Number(data.total_questions) || totalQuestions.value
      if (Number.isInteger(data.current_question_index)) {
        currentIndex.value = Math.min(
          data.current_question_index,
          Math.max(totalQuestions.value - 1, 0)
        )
      }
      finished.value = data.status === 'completed'
    } else {
      const indices = msgList.map(m => m.question_index).filter(i => i != null)
      if (indices.length) currentIndex.value = Math.max(...indices)
    }
  } catch (e) {
    console.error('加载消息失败:', e)
  }

  // 完成准备动画
  preparePercent.value = 100
  clearInterval(barTimer)
  clearInterval(tipTimer)
  setTimeout(() => { preparing.value = false }, 600)
  nextTick(scrollToBottom)
})

async function handleSubmit() {
  if (!answer.value.trim() || thinking.value) return
  const myAnswer = answer.value.trim()
  if (myAnswer.length > ANSWER_MAX_LENGTH) {
    messages.value.push({ role: 'interviewer', content: `回答最多 ${ANSWER_MAX_LENGTH} 个字符，请适当精简后重试。` })
    scrollToBottom()
    return
  }
  let submission = pendingSubmission.value
  if (submission && submission.question_index === currentIndex.value) {
    if (submission.answer !== myAnswer) {
      answer.value = submission.answer
      messages.value.push({ role: 'interviewer', content: '上次请求未成功，请先重试原答案。' })
      return
    }
  } else {
    submission = {
      question_index: currentIndex.value,
      answer: myAnswer,
      idempotency_key: crypto.randomUUID()
    }
    pendingSubmission.value = submission
    messages.value.push({ role: 'candidate', content: myAnswer })
  }
  answer.value = ''
  scrollToBottom()
  thinking.value = true
  streamingText.value = ''

  try {
    await submitAnswerStream(interviewId, submission,
      (chunk) => {
        streamingText.value += chunk
        scrollToBottom()
      },
      (data) => {
        if (data.feedback) messages.value.push({ role: 'interviewer', content: data.feedback, score: data.score })
        streamingText.value = ''
        const lastCandidate = [...messages.value].reverse().find(m => m.role === 'candidate')
        if (lastCandidate) lastCandidate.score = data.score
        pendingSubmission.value = null

        if (data.is_finished) {
          finished.value = true
        } else if (data.next_question) {
          currentIndex.value = data.question_index + 1
          messages.value.push({ role: 'interviewer', content: data.next_question })
        }
        scrollToBottom()
      }
    )
  } catch (e) {
    streamingText.value = ''
    answer.value = submission.answer
    messages.value.push({ role: 'interviewer', content: '⚠️ 出错了：' + e.message })
    scrollToBottom()
  } finally {
    thinking.value = false
  }
}

function openCurrentFeedback() {
  const lastQ = [...messages.value].reverse().find(m => m.role === 'interviewer')
  if (!lastQ) { alert('暂无题目可质疑'); return }
  feedbackTarget.value = lastQ
  feedbackForm.type = 'question_error'
  feedbackForm.content = ''
  showFeedbackModal.value = true
}

async function submitFeedback() {
  if (!feedbackForm.content.trim() || !feedbackTarget.value) return
  feedbackSubmitting.value = true
  try {
    await submitQuestionFeedback(interviewId, {
      question_text: feedbackTarget.value.content,
      feedback_type: feedbackForm.type,
      content: feedbackForm.content,
    })
    alert('反馈已提交，感谢你的意见！')
    showFeedbackModal.value = false
  } catch (e) { alert('提交失败: ' + e.message) }
  finally { feedbackSubmitting.value = false }
}
</script>

<style scoped>
.interview-page { display: flex; flex-direction: column; height: 100vh; max-width: 800px; margin: 0 auto; }

/* 准备动画 */
.prepare-overlay {
  position: fixed; inset: 0; background: #f5f7fa;
  display: flex; align-items: center; justify-content: center; z-index: 200;
}
.prepare-card { text-align: center; padding: 40px; }
.ai-face-large { animation: faceFloat 2s ease-in-out infinite; }
@keyframes faceFloat {
  0%, 100% { transform: translateY(0); }
  50% { transform: translateY(-8px); }
}
.prepare-progress {
  width: 280px; height: 6px; background: #e5e7eb; border-radius: 3px;
  margin: 16px auto 0; overflow: hidden;
}
.prepare-bar {
  height: 100%; background: linear-gradient(90deg, #4f46e5, #7c3aed);
  border-radius: 3px; transition: width 0.3s ease;
}

/* 顶部 */
.interview-header {
  display: flex; align-items: center; justify-content: space-between;
  padding: 12px 20px; background: white; border-bottom: 1px solid #e5e7eb;
  font-size: 14px; font-weight: 600;
}
.progress { color: #6b7280; font-weight: 400; }

/* 聊天 */
.chat-area { flex: 1; overflow-y: auto; padding: 20px; display: flex; flex-direction: column; gap: 16px; }
.message { display: flex; align-items: flex-start; gap: 10px; }
.message.interviewer { justify-content: flex-start; }
.message.candidate { justify-content: flex-end; }

/* 头像 */
.avatar-col { flex-shrink: 0; margin-top: 2px; }
.ai-avatar { border-radius: 50%; filter: drop-shadow(0 1px 2px rgba(0,0,0,0.1)); }
.ai-avatar.thinking { animation: avatarPulse 1.5s ease-in-out infinite; }
@keyframes avatarPulse {
  0%, 100% { filter: drop-shadow(0 0 0 rgba(79,70,229,0)); }
  50% { filter: drop-shadow(0 0 8px rgba(79,70,229,0.4)); }
}
.user-avatar { width: 36px; height: 36px; border-radius: 50%; object-fit: cover; }
.user-avatar-placeholder {
  width: 36px; height: 36px; border-radius: 50%;
  background: linear-gradient(135deg, #4f46e5, #7c3aed);
  color: white; display: flex; align-items: center; justify-content: center;
  font-size: 14px; font-weight: 600;
}

/* 气泡 */
.bubble { max-width: 70%; padding: 12px 16px; border-radius: 12px; font-size: 14px; line-height: 1.6; }
.interviewer .bubble { background: white; border: 1px solid #e5e7eb; border-bottom-left-radius: 4px; }
.candidate .bubble { background: #4f46e5; color: white; border-bottom-right-radius: 4px; }
.thinking-bubble { color: #6b7280; font-style: italic; }
.dot-animation .dots::after { content: ''; animation: dots 1.5s steps(4, end) infinite; }
@keyframes dots {
  0% { content: ''; } 25% { content: '.'; } 50% { content: '..'; } 75% { content: '...'; } 100% { content: ''; }
}
.streaming-content { display: inline; }
.cursor-blink { display: inline; animation: blink 0.8s step-end infinite; color: #4f46e5; font-size: 14px; }
@keyframes blink { 0%, 100% { opacity: 1; } 50% { opacity: 0; } }
.bubble-score { margin-top: 8px; padding-top: 8px; border-top: 1px solid rgba(255,255,255,0.2); font-size: 13px; }
.interviewer .bubble-score { border-top-color: #e5e7eb; }

/* 输入 */
.input-area { padding: 16px 20px; background: white; border-top: 1px solid #e5e7eb; display: flex; gap: 12px; align-items: flex-end; }
.answer-input-wrap { flex: 1; min-width: 0; position: relative; }
.input-area textarea { width: 100%; resize: none; font-family: inherit; padding-bottom: 24px; }
.answer-count { position: absolute; right: 10px; bottom: 7px; color: #6b7280; font-size: 12px; line-height: 1; }
.answer-count.warning { color: #b45309; font-weight: 600; }
.input-area.finished { justify-content: center; align-items: center; padding: 24px; gap: 16px; }
.input-area.finished p { font-size: 18px; font-weight: 600; }

/* 反馈按钮 */
.btn-report { background: transparent; border: 1px solid #e5e7eb; color: #9ca3af; font-size: 12px; cursor: pointer; padding: 6px 14px; border-radius: 6px; }
.btn-report:hover { color: #dc2626; border-color: #fca5a5; background: #fef2f2; }

/* 反馈弹窗 */
.modal-mask { position: fixed; inset: 0; background: rgba(0,0,0,0.45); display: flex; align-items: center; justify-content: center; z-index: 1000; }
.feedback-modal { background: white; border-radius: 10px; width: 480px; max-width: 92vw; }
.modal-header { display: flex; justify-content: space-between; align-items: center; padding: 16px 20px; border-bottom: 1px solid #f3f4f6; }
.modal-header h3 { font-size: 16px; font-weight: 600; margin: 0; }
.close-btn { background: transparent; border: none; font-size: 22px; cursor: pointer; color: #9ca3af; }
.modal-body { padding: 20px; }
.fb-question { font-size: 13px; color: #6b7280; background: #f9fafb; padding: 10px; border-radius: 6px; margin-bottom: 14px; }
.modal-body label { display: block; font-size: 13px; color: #374151; margin-bottom: 6px; font-weight: 500; }
.modal-body select, .modal-body textarea { width: 100%; padding: 8px 12px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 14px; outline: none; resize: vertical; }
.modal-body select:focus, .modal-body textarea:focus { border-color: #4f46e5; }
.modal-footer { padding: 14px 20px; border-top: 1px solid #f3f4f6; display: flex; justify-content: flex-end; gap: 8px; }
</style>
