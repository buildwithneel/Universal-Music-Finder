/** Non-secret runtime configuration sourced from Vite environment variables. */
export const env = {
  apiBaseUrl: (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/+$/, '') || 'http://127.0.0.1:8000/api/v1',
  appName: (import.meta.env.VITE_APP_NAME as string | undefined) || 'Universal Music Finder',
  maxUploadSizeMb: Number(import.meta.env.VITE_MAX_UPLOAD_SIZE_MB || 100),
} as const;
