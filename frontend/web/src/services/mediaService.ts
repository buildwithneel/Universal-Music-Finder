import { apiClient } from '@/lib/apiClient';
import type { MediaProcessResponse, MediaResponse } from '@/types/api';

export const mediaService = {
  async upload(
    file: File,
    options?: {
      onUploadProgress?: (percent: number) => void;
      signal?: AbortSignal;
    },
  ): Promise<MediaResponse> {
    const formData = new FormData();
    formData.append('file', file);

    const { data } = await apiClient.post<MediaResponse>('/media/upload', formData, {
      signal: options?.signal,
      timeout: 120000,
      onUploadProgress: (evt) => {
        if (!options?.onUploadProgress) return;
        const total = evt.total || file.size;
        if (total > 0) {
          options.onUploadProgress(Math.min(100, Math.round((evt.loaded * 100) / total)));
        }
      },
    });
    return data;
  },

  async process(mediaId: string): Promise<MediaProcessResponse> {
    const { data } = await apiClient.post<MediaProcessResponse>(`/media/${mediaId}/process`);
    return data;
  },

  async getById(mediaId: string): Promise<MediaResponse> {
    const { data } = await apiClient.get<MediaResponse>(`/media/${mediaId}`);
    return data;
  },

  async delete(mediaId: string): Promise<{ id: string; message: string }> {
    const { data } = await apiClient.delete<{ id: string; message: string }>(`/media/${mediaId}`);
    return data;
  },
};
