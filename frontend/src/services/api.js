import axios from 'axios'

// Set VITE_API_URL in frontend/.env to point at another backend
const BASE_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000/api/v1'

const API = axios.create({
  baseURL: BASE_URL
})

// The login token travels in the Authorization header, never in the URL
const auth = (token) => ({
  headers: { Authorization: `Bearer ${token}` },
  authRequired: true
})

// An expired or invalid token: clear the saved login and go to the login page
API.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401 && error.config?.authRequired) {
      try {
        localStorage.removeItem('ascent_token')
        localStorage.removeItem('ascent_student')
      } catch {
        // storage unavailable: nothing to clear
      }
      if (window.location.pathname !== '/login') {
        window.location.assign('/login')
      }
    }
    return Promise.reject(error)
  }
)

// ---------- Auth ----------
export const signup = (data) =>
  API.post('/auth/signup', data)

export const login = (data) =>
  API.post('/auth/login', data)

export const getMe = (token) =>
  API.get('/auth/me', auth(token))

// ---------- Profile ----------
export const saveGATEDetails = (data, token) =>
  API.post('/profile/gate', data, auth(token))

export const savePersonalDetails = (data, token) =>
  API.post('/profile/personal', data, auth(token))

export const saveBranchPreferences = (data, token) =>
  API.post('/profile/branches', data, auth(token))

export const saveLocationPreferences = (data, token) =>
  API.post('/profile/location', data, auth(token))

export const saveConstraints = (data, token) =>
  API.post('/profile/constraints', data, auth(token))

export const getProfile = (token) =>
  API.get('/profile', auth(token))

export const getAllNits = () =>
  API.get('/nits')

// ---------- Recommendations ----------
export const getRecommendations = (token) =>
  API.get('/recommend', auth(token))

// ---------- Choice Filing ----------
export const getChoiceFilingPart1 = (token) =>
  API.get('/choice-filing/part1', auth(token))

// One endpoint for all three parts (1 regular, 2 special, 3 national spot)
export const getRoundList = (
  token, part, currentNIT = '', currentBranch = ''
) =>
  API.get('/choice-filing/round-list', {
    ...auth(token),
    params: {
      part,
      current_nit: currentNIT,
      current_branch: currentBranch
    }
  })

export const getChoiceFilingPart2 = (token, currentAllocation) =>
  API.post('/choice-filing/part2', null, {
    ...auth(token),
    params: { current_allocation: currentAllocation }
  })

// ---------- Advisor ----------
export const getAdvisor = (
  token, currentNIT, currentBranch, targetNIT, targetBranch, roundNo = 0
) =>
  API.post('/advisor', null, {
    ...auth(token),
    params: {
      current_nit: currentNIT,
      current_branch: currentBranch,
      target_nit: targetNIT,
      target_branch: targetBranch,
      round_no: roundNo
    }
  })

// ---------- Update Profile ----------
export const updateGATEDetails = (data, token) =>
  API.post('/profile/gate', data, auth(token))

export const updatePersonalDetails = (data, token) =>
  API.post('/profile/personal', data, auth(token))

export const updateBranchPreferences = (data, token) =>
  API.post('/profile/branches', data, auth(token))

export const updateLocationPreferences = (data, token) =>
  API.post('/profile/location', data, auth(token))

export const updateConstraints = (data, token) =>
  API.post('/profile/constraints', data, auth(token))

// ---------- Student CV ----------

export const uploadCV = (token, file) => {
  const formData = new FormData()
  formData.append('file', file)
  const config = auth(token)
  return API.post('/profile/cv', formData, {
    ...config,
    headers: {
      ...config.headers,
      'Content-Type': 'multipart/form-data'
    }
  })
}

export const confirmCV = (
  token,
  btech_branch,
  btech_cgpa,
  confirmed = true,
  use_in_recommendations = true
) =>
  API.post('/profile/cv/confirm', null, {
    ...auth(token),
    params: {
      btech_branch,
      btech_cgpa,
      confirmed,
      use_in_recommendations
    }
  })

export const toggleCVInRecommendations = (token, use) =>
  API.post('/profile/cv/toggle', null, {
    ...auth(token),
    params: { use_in_recommendations: use }
  })
