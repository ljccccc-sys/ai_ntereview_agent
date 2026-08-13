import api from './request'

const ANSWER_MAX_LENGTH = 20000

function formatValidationError(error) {
  const details = Array.isArray(error?.data) ? error.data : error?.detail
  if (!Array.isArray(details)) return null

  const issue = details[0]
  const field = Array.isArray(issue?.loc) ? issue.loc.at(-1) : null
  if (field === 'answer' && issue?.type === 'string_too_long') {
    return `回答最多 ${ANSWER_MAX_LENGTH} 个字符，请适当精简后重试`
  }
  if (field === 'answer' && issue?.type === 'string_too_short') {
    return '回答不能为空'
  }
  return issue?.msg || issue?.message || null
}

export function startInterview(data) {
  return api.post('/interviews/start', data)
}

export function submitAnswer(interviewId, payload) {
  return api.post(`/interviews/${interviewId}/answer`, payload)
}

export async function submitAnswerStream(interviewId, payload, onChunk, onDone) {
  const authStore = (await import('../stores/auth')).useAuthStore()
  const response = await fetch(`/api/v1/interviews/${interviewId}/answer/stream`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${authStore.token}`
    },
    body: JSON.stringify(payload)
  })

  if (!response.ok) {
    let message = `请求失败 (${response.status})`
    try {
      const error = await response.json()
      message = formatValidationError(error) || error.message || error.detail || message
    } catch (_) {
      // Keep the HTTP status message when the response is not JSON.
    }
    throw new Error(message)
  }
  if (!response.body) throw new Error('浏览器未提供流式响应体')

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })

    buffer = buffer.replace(/\r\n/g, '\n')
    const blocks = buffer.split('\n\n')
    buffer = blocks.pop() || ''

    for (const block of blocks) {
      let eventName = 'message'
      const dataLines = []
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) eventName = line.slice(6).trim()
        if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart())
      }
      if (!dataLines.length) continue
      const data = JSON.parse(dataLines.join('\n'))
      if (eventName === 'feedback_delta') {
        onChunk(data.delta)
      } else if (eventName === 'evaluation_completed') {
        onDone(data)
      } else if (eventName === 'error') {
        throw new Error(data.message || '评分失败')
      }
    }
  }
}

export function getReport(interviewId) {
  return api.get(`/interviews/${interviewId}/report`)
}

export function getMessages(interviewId) {
  return api.get(`/interviews/${interviewId}/messages`)
}

export function getInterviews() {
  return api.get('/interviews')
}

export function deleteInterview(interviewId) {
  return api.delete(`/interviews/${interviewId}`)
}

export function submitQuestionFeedback(interviewId, data) {
  return api.post(`/interviews/${interviewId}/feedback`, data)
}
