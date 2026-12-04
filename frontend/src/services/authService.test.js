import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, ApiErrorKind } from './apiClient'
import {
  changePassword,
  confirmPasswordReset,
  exchangeGoogleCode,
  getCurrentUser,
  login,
  logout,
  register,
  registerCourierAccount,
  registerMerchantAccount,
  requestPasswordReset,
} from './authService'
import { API_BASE_URL } from './config'
import { getAccessToken, getSession, saveSession } from './tokenStorage'

const USER = {
  id: 1,
  name: 'Test Customer',
  email: 'customer@example.com',
  role: 'CUSTOMER',
  status: 'ACTIVE',
  createdAt: '2026-01-01T00:00:00Z',
}

function jsonResponse(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('authService', () => {
  let fetchMock

  beforeEach(() => {
    sessionStorage.clear()
    fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  describe('register', () => {
    it('posts the customer details and returns the created user', async () => {
      fetchMock.mockResolvedValue(jsonResponse(201, USER))

      await expect(register({
        name: 'Test Customer',
        email: 'customer@example.com',
        phone: '0771234567',
        address: '1 Main St',
        password: 'password123',
      })).resolves.toEqual(USER)

      const [url, init] = fetchMock.mock.calls[0]
      expect(url).toBe(`${API_BASE_URL}/api/auth/register`)
      expect(init.method).toBe('POST')
      expect(JSON.parse(init.body)).toEqual({
        name: 'Test Customer',
        email: 'customer@example.com',
        phone: '0771234567',
        address: '1 Main St',
        password: 'password123',
      })
      expect(init.headers.Authorization).toBeUndefined()
      expect(getSession()).toBeNull()
    })

    it('surfaces a duplicate email conflict', async () => {
      fetchMock.mockResolvedValue(jsonResponse(409, { error: 'Email is already registered' }))

      const error = await register({ name: 'A', email: 'taken@example.com', password: 'password123' }).catch((e) => e)

      expect(error).toBeInstanceOf(ApiError)
      expect(error.status).toBe(409)
      expect(error.message).toBe('Email is already registered')
    })
  })

  describe('login', () => {
    const loginResponse = {
      accessToken: 'signed.jwt.token',
      tokenType: 'Bearer',
      expiresIn: 900,
      user: USER,
    }

    it('posts credentials, stores the token and returns the user and expiry', async () => {
      fetchMock.mockResolvedValue(jsonResponse(200, loginResponse))
      const before = Date.now()

      const result = await login('customer@example.com', 'password123')

      const [url, init] = fetchMock.mock.calls[0]
      expect(url).toBe(`${API_BASE_URL}/api/auth/login`)
      expect(init.method).toBe('POST')
      expect(JSON.parse(init.body)).toEqual({
        email: 'customer@example.com',
        password: 'password123',
        rememberMe: false,
      })
      expect(result.user).toEqual(USER)
      expect(result).not.toHaveProperty('accessToken')
      expect(result.expiresAt).toBeGreaterThanOrEqual(before + 900_000)
      expect(getAccessToken()).toBe('signed.jwt.token')
      expect(JSON.stringify({ ...sessionStorage })).not.toContain('password123')
    })

    it.each([
      [401, 'Invalid email or password'],
      [403, 'This account is not permitted to sign in'],
    ])('does not store a session when login fails with %i', async (status, message) => {
      fetchMock.mockResolvedValue(jsonResponse(status, { error: message }))

      const error = await login('customer@example.com', 'wrong').catch((e) => e)

      expect(error.status).toBe(status)
      expect(error.message).toBe(message)
      expect(getSession()).toBeNull()
    })

    it.each([
      ['missing token', { ...loginResponse, accessToken: undefined }],
      ['wrong token type', { ...loginResponse, tokenType: 'Basic' }],
      ['invalid expiry', { ...loginResponse, expiresIn: 0 }],
      ['missing user', { ...loginResponse, user: null }],
    ])('rejects a malformed login response (%s)', async (_label, body) => {
      fetchMock.mockResolvedValue(jsonResponse(200, body))

      const error = await login('customer@example.com', 'password123').catch((e) => e)

      expect(error).toBeInstanceOf(ApiError)
      expect(error.kind).toBe(ApiErrorKind.INVALID_RESPONSE)
      expect(getSession()).toBeNull()
    })
  })

  describe('exchangeGoogleCode', () => {
    const VERIFIER = 'v'.repeat(43)
    const loginResponse = {
      accessToken: 'google.jwt.token',
      tokenType: 'Bearer',
      expiresIn: 900,
      user: USER,
    }

    it('posts the code and verifier, stores the token and returns the user', async () => {
      fetchMock.mockResolvedValue(jsonResponse(200, loginResponse))

      const result = await exchangeGoogleCode('one-time-code', VERIFIER)

      const [url, init] = fetchMock.mock.calls[0]
      expect(url).toBe(`${API_BASE_URL}/api/auth/google/exchange`)
      expect(init.method).toBe('POST')
      expect(init.headers.Authorization).toBeUndefined()
      expect(JSON.parse(init.body)).toEqual({ code: 'one-time-code', verifier: VERIFIER })
      expect(result.user).toEqual(USER)
      expect(result).not.toHaveProperty('accessToken')
      expect(getAccessToken()).toBe('google.jwt.token')
    })

    it('does not store a session when the code is rejected', async () => {
      fetchMock.mockResolvedValue(jsonResponse(401, { error: 'Invalid or expired sign-in code' }))

      const error = await exchangeGoogleCode('used-code', VERIFIER).catch((e) => e)

      expect(error.status).toBe(401)
      expect(getSession()).toBeNull()
    })

    it('validates the response exactly like a password login', async () => {
      fetchMock.mockResolvedValue(jsonResponse(200, { ...loginResponse, tokenType: 'Basic' }))

      const error = await exchangeGoogleCode('one-time-code', VERIFIER).catch((e) => e)

      expect(error.kind).toBe(ApiErrorKind.INVALID_RESPONSE)
      expect(getSession()).toBeNull()
    })
  })

  describe('getCurrentUser', () => {
    it('requests the profile with the bearer token', async () => {
      saveSession('signed.jwt.token', 900)
      fetchMock.mockResolvedValue(jsonResponse(200, USER))

      await expect(getCurrentUser()).resolves.toEqual(USER)

      const [url, init] = fetchMock.mock.calls[0]
      expect(url).toBe(`${API_BASE_URL}/api/users/me`)
      expect(init.method).toBe('GET')
      expect(init.headers.Authorization).toBe('Bearer signed.jwt.token')
    })

    it('surfaces a rejected token', async () => {
      saveSession('stale.jwt.token', 900)
      fetchMock.mockResolvedValue(
        jsonResponse(401, { error: 'Invalid or expired access token' }))

      const error = await getCurrentUser().catch((e) => e)

      expect(error.status).toBe(401)
      expect(error.message).toBe('Invalid or expired access token')
    })

    it('does not call the server without a session', async () => {
      const error = await getCurrentUser().catch((e) => e)

      expect(error.kind).toBe(ApiErrorKind.UNAUTHENTICATED)
      expect(fetchMock).not.toHaveBeenCalled()
    })
  })

  describe('remember me', () => {
    const loginResponse = {
      accessToken: 'remembered-token', tokenType: 'Bearer', expiresIn: 900, user: USER,
    }

    it('keeps the session in this tab only by default', async () => {
      fetchMock.mockResolvedValue(jsonResponse(200, loginResponse))
      await login('customer@example.com', 'password123')

      expect(sessionStorage.getItem('swiftdrop.accessToken')).toBe('remembered-token')
      expect(localStorage.getItem('swiftdrop.accessToken')).toBeNull()
    })

    it('keeps the session across browser restarts when asked', async () => {
      fetchMock.mockResolvedValue(jsonResponse(200, loginResponse))
      await login('customer@example.com', 'password123', { remember: true })

      expect(localStorage.getItem('swiftdrop.accessToken')).toBe('remembered-token')
      expect(sessionStorage.getItem('swiftdrop.accessToken')).toBeNull()
      expect(JSON.parse(fetchMock.mock.calls[0][1].body))
        .toEqual({ email: 'customer@example.com', password: 'password123', rememberMe: true })
    })
  })

  describe('requestPasswordReset', () => {
    it('requests an emailed reset link without authentication', async () => {
      fetchMock.mockResolvedValue(jsonResponse(202, { message: 'If an account exists, a link has been sent' }))

      await requestPasswordReset('user@example.com')

      expect(fetchMock).toHaveBeenCalledOnce()
      const [url, init] = fetchMock.mock.calls[0]
      expect(url).toBe(`${API_BASE_URL}/api/auth/password-reset/request`)
      expect(init.method).toBe('POST')
      expect(JSON.parse(init.body)).toEqual({ email: 'user@example.com' })
      expect(init.headers.Authorization).toBeUndefined()
    })
  })

  describe('Phase 4 endpoints', () => {
    it.each([
      [registerMerchantAccount, '/api/auth/register/merchant'],
      [registerCourierAccount, '/api/auth/register/courier'],
    ])('registers through %o without ever sending a role', async (register, path) => {
      fetchMock.mockResolvedValue(jsonResponse(201, { ...USER, status: 'PENDING_APPROVAL' }))

      await register({
        name: 'N', email: 'n@example.com', password: 'password123', role: 'ADMIN', status: 'ACTIVE',
      })

      const [url, init] = fetchMock.mock.calls[0]
      expect(url).toBe(`${API_BASE_URL}${path}`)
      expect(JSON.parse(init.body)).toEqual({ name: 'N', email: 'n@example.com', password: 'password123' })
    })

    it('logs out with the stored token', async () => {
      saveSession('token-1', 900)
      fetchMock.mockResolvedValue(new Response(null, { status: 204 }))

      await expect(logout()).resolves.toBeNull()

      const [url, init] = fetchMock.mock.calls[0]
      expect(url).toBe(`${API_BASE_URL}/api/auth/logout`)
      expect(init.method).toBe('POST')
      expect(init.headers.Authorization).toBe('Bearer token-1')
    })

    it('confirms a password reset without authentication', async () => {
      fetchMock.mockResolvedValue(jsonResponse(200, { message: 'Password has been reset' }))

      await confirmPasswordReset('one-time-token', 'new-password-456')

      const [url, init] = fetchMock.mock.calls[0]
      expect(url).toBe(`${API_BASE_URL}/api/auth/password-reset/confirm`)
      expect(JSON.parse(init.body)).toEqual({ token: 'one-time-token', newPassword: 'new-password-456' })
      expect(init.headers.Authorization).toBeUndefined()
    })
  })

  describe('refresh tokens', () => {
    const withRefresh = {
      accessToken: 'access-1',
      tokenType: 'Bearer',
      expiresIn: 900,
      refreshToken: 'refresh-1',
      refreshExpiresIn: 86_400,
      user: USER,
    }

    beforeEach(() => {
      localStorage.clear()
    })

    it('stores the refresh token from a login', async () => {
      fetchMock.mockResolvedValue(jsonResponse(200, withRefresh))

      await login('customer@example.com', 'password123')

      expect(getSession()).toMatchObject({ accessToken: 'access-1', refreshToken: 'refresh-1' })
    })

    it('stores the refresh token from a Google sign-in', async () => {
      fetchMock.mockResolvedValue(jsonResponse(200, withRefresh))

      await exchangeGoogleCode('code', 'v'.repeat(43))

      expect(getSession()).toMatchObject({ refreshToken: 'refresh-1' })
    })

    it('rejects a login response with an unusable refresh token', async () => {
      fetchMock.mockResolvedValue(jsonResponse(200, { ...withRefresh, refreshExpiresIn: 0 }))

      const error = await login('customer@example.com', 'password123').catch((e) => e)

      expect(error.kind).toBe(ApiErrorKind.INVALID_RESPONSE)
      expect(getSession()).toBeNull()
    })

    it('keeps this session signed in after a password change', async () => {
      saveSession('access-1', 900, undefined, {
        persistent: true, refreshToken: 'refresh-1', refreshExpiresInSeconds: 86_400,
      })
      fetchMock.mockResolvedValue(jsonResponse(200, {
        ...withRefresh, accessToken: 'access-2', refreshToken: 'refresh-2',
      }))

      await changePassword({
        currentPassword: 'password123', newPassword: 'new-password-1',
        confirmPassword: 'new-password-1',
      })

      const [url, init] = fetchMock.mock.calls[0]
      expect(url).toBe(`${API_BASE_URL}/api/users/me/change-password`)
      expect(init.headers.Authorization).toBe('Bearer access-1')
      expect(JSON.parse(init.body)).toMatchObject({ rememberMe: true })
      expect(localStorage.getItem('swiftdrop.accessToken')).toBe('access-2')
      expect(localStorage.getItem('swiftdrop.refreshToken')).toBe('refresh-2')
    })
  })
})
