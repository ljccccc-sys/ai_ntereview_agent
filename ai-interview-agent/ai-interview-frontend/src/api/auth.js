import api from './request'

export function register(data) {
  return api.post('/auth/register', data)
}

export function login(email, password) {
  return api.post('/auth/login', { email, password })
}

export function getMe() {
  return api.get('/auth/me')
}

export function sendPasswordResetCode(email) {
  return api.post('/auth/password-reset/send-code', { email })
}

export function verifyPasswordResetCode(email, code) {
  return api.post('/auth/password-reset/verify-code', { email, code })
}

export function resetPassword(resetToken, newPassword, confirmPassword) {
  return api.post('/auth/password-reset/reset', {
    reset_token: resetToken,
    new_password: newPassword,
    confirm_password: confirmPassword
  })
}
