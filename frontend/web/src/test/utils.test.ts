import { AxiosError, AxiosHeaders } from 'axios';
import { describe, expect, it } from 'vitest';
import { extractNormalizedError } from '@/lib/apiClient';
import { formatDurationMs, formatFileSize, formatTimestamp, formatTimeRange } from '@/utils/format';
import {
  loginSchema,
  registerSchema,
  urlRecognitionSchema,
  validateMediaFile,
} from '@/utils/validation';

describe('validation utilities', () => {
  it('accepts supported audio and video extensions within limit', () => {
    const mp3 = new File([new Uint8Array(1024)], 'sample.mp3', { type: 'audio/mpeg' });
    const mp4 = new File([new Uint8Array(2048)], 'clip.MP4', { type: 'video/mp4' });
    expect(validateMediaFile(mp3, 100)).toBeNull();
    expect(validateMediaFile(mp4, 100)).toBeNull();
  });

  it('rejects empty, oversized, and unsupported media files', () => {
    const empty = new File([], 'empty.mp3', { type: 'audio/mpeg' });
    expect(validateMediaFile(empty)).toContain('empty');

    const badExt = new File([new Uint8Array(50)], 'document.pdf', { type: 'application/pdf' });
    expect(validateMediaFile(badExt)).toContain('Unsupported file extension');

    const bigFile = new File([new Uint8Array(1024 * 1024 * 2)], 'big.wav', { type: 'audio/wav' });
    expect(validateMediaFile(bigFile, 1)).toContain('exceeds the 1 MB');
  });

  it('validates login and registration schemas strictly', () => {
    expect(loginSchema.safeParse({ email: 'bad', password: '' }).success).toBe(false);
    expect(loginSchema.safeParse({ email: 'user@example.com', password: 'Password123' }).success).toBe(
      true,
    );

    const mismatch = registerSchema.safeParse({
      full_name: 'Neel',
      email: 'neel@example.com',
      password: 'Password123',
      confirmPassword: 'Password124',
    });
    expect(mismatch.success).toBe(false);

    const weakPwd = registerSchema.safeParse({
      full_name: 'Neel',
      email: 'neel@example.com',
      password: 'onlyletters',
      confirmPassword: 'onlyletters',
    });
    expect(weakPwd.success).toBe(false);
  });

  it('validates http/https URLs for media URL form', () => {
    expect(urlRecognitionSchema.safeParse({ url: 'ftp://example.com/a.mp3' }).success).toBe(false);
    expect(
      urlRecognitionSchema.safeParse({ url: 'https://example.com/track.mp3' }).success,
    ).toBe(true);
  });
});

describe('format utilities', () => {
  it('formats timestamps, ranges, durations, and byte sizes', () => {
    expect(formatTimestamp(0)).toBe('00:00');
    expect(formatTimestamp(75)).toBe('01:15');
    expect(formatTimestamp(3661)).toBe('1:01:01');
    expect(formatTimeRange(12, 48)).toBe('00:12 – 00:48');
    expect(formatTimeRange(12, null)).toBe('00:12');
    expect(formatDurationMs(214000)).toBe('03:34');
    expect(formatFileSize(1536)).toBe('1.5 KB');
  });
});

describe('API error normalization', () => {
  it('extracts structured validation details and Retry-After headers', () => {
    const headers = new AxiosHeaders({ 'retry-after': '42' });
    const err = new AxiosError(
      'Unprocessable',
      'ERR_BAD_REQUEST',
      undefined,
      undefined,
      {
        status: 422,
        statusText: 'Unprocessable Entity',
        headers,
        config: { headers },
        data: {
          error: {
            code: 'VALIDATION_ERROR',
            message: 'Validation failed',
            details: [{ field: 'body.email', message: 'Invalid email format' }],
          },
        },
      },
    );

    const normalized = extractNormalizedError(err);
    expect(normalized.status).toBe(422);
    expect(normalized.code).toBe('VALIDATION_ERROR');
    expect(normalized.retryAfterSeconds).toBe(42);
    expect(normalized.fieldErrors?.email).toBe('Invalid email format');
  });

  it('maps timeout and network errors consistently', () => {
    const timeoutErr = new AxiosError('timeout', 'ECONNABORTED');
    expect(extractNormalizedError(timeoutErr).code).toBe('REQUEST_TIMEOUT');

    const networkErr = new AxiosError('Network Error', 'ERR_NETWORK');
    expect(extractNormalizedError(networkErr).code).toBe('NETWORK_ERROR');
  });
});
