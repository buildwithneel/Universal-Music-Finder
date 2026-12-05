import { z } from 'zod';
import { env } from '@/lib/env';

export const SUPPORTED_AUDIO_EXTENSIONS = ['.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg'] as const;
export const SUPPORTED_VIDEO_EXTENSIONS = ['.mp4', '.mov', '.mkv', '.webm'] as const;
export const SUPPORTED_MEDIA_EXTENSIONS = [
  ...SUPPORTED_AUDIO_EXTENSIONS,
  ...SUPPORTED_VIDEO_EXTENSIONS,
] as const;

export const SUPPORTED_ACCEPT_ATTR =
  '.mp3,.wav,.m4a,.aac,.flac,.ogg,.mp4,.mov,.mkv,.webm,audio/*,video/*';

export function getFileExtension(filename: string): string {
  const idx = filename.lastIndexOf('.');
  return idx >= 0 ? filename.slice(idx).toLowerCase() : '';
}

export function validateMediaFile(file: File, maxSizeMb = env.maxUploadSizeMb): string | null {
  if (!file || file.size <= 0) {
    return 'Selected file is empty (0 bytes).';
  }
  const maxBytes = maxSizeMb * 1024 * 1024;
  if (file.size > maxBytes) {
    return `File exceeds the ${maxSizeMb} MB upload limit.`;
  }
  const ext = getFileExtension(file.name);
  if (!SUPPORTED_MEDIA_EXTENSIONS.includes(ext as (typeof SUPPORTED_MEDIA_EXTENSIONS)[number])) {
    return `Unsupported file extension "${ext || 'none'}". Supported formats: ${SUPPORTED_MEDIA_EXTENSIONS.join(', ')}.`;
  }
  return null;
}

export const loginSchema = z.object({
  email: z.string().trim().email('Enter a valid email address.'),
  password: z.string().min(1, 'Password is required.').max(128),
  rememberSession: z.boolean().optional(),
});

export const registerSchema = z
  .object({
    full_name: z
      .string()
      .trim()
      .min(1, 'Full name is required.')
      .max(255, 'Full name must be 255 characters or fewer.'),
    email: z.string().trim().email('Enter a valid email address.'),
    password: z
      .string()
      .min(8, 'Password must be at least 8 characters long.')
      .max(128, 'Password must be 128 characters or fewer.')
      .refine((v) => v.trim() === v, 'Password must not start or end with spaces.')
      .refine(
        (v) => /[a-zA-Z]/.test(v) && /\d/.test(v),
        'Password must contain at least one letter and one number.',
      ),
    confirmPassword: z.string().min(1, 'Please confirm your password.'),
    rememberSession: z.boolean().optional(),
  })
  .refine((data) => data.password === data.confirmPassword, {
    message: 'Passwords do not match.',
    path: ['confirmPassword'],
  });

export const urlRecognitionSchema = z.object({
  url: z
    .string()
    .trim()
    .url('Enter a valid http:// or https:// media URL.')
    .refine(
      (val) => val.startsWith('http://') || val.startsWith('https://'),
      'URL must use http:// or https:// protocol.',
    ),
});

export type LoginFormValues = z.infer<typeof loginSchema>;
export type RegisterFormValues = z.infer<typeof registerSchema>;
export type UrlRecognitionFormValues = z.infer<typeof urlRecognitionSchema>;
