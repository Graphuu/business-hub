import axios from 'axios'

export const SIGNED_OUT_EVENT = 'bh:signed-out'

const client = axios.create({ baseURL: '/api' })

// An expired or revoked session: AuthProvider listens and shows the sign-in page.
client.interceptors.response.use(undefined, (error) => {
  if (error.response?.status === 401 && !error.config.url.startsWith('/auth/')) window.dispatchEvent(new Event(SIGNED_OUT_EVENT))
  return Promise.reject(error)
})

export default client
