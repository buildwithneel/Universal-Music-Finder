import { describe, expect, it, vi } from 'vitest';
import { Route, Routes } from 'react-router-dom';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RecognizePage } from '@/pages/app/RecognizePage';
import { mediaService } from '@/services/mediaService';
import { jobsService, recognitionService } from '@/services/recognitionService';
import { renderWithProviders } from '@/test/testUtils';

describe('RecognizePage workflows', () => {
  it('shows validation error for unsupported file uploads', async () => {
    renderWithProviders(
      <Routes>
        <Route path="/recognize" element={<RecognizePage />} />
      </Routes>,
      { initialEntries: ['/recognize'] },
    );

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    expect(fileInput).toBeTruthy();

    const invalidFile = new File([new Uint8Array(64)], 'notes.txt', { type: 'text/plain' });
    fireEvent.change(fileInput, { target: { files: [invalidFile] } });

    expect(await screen.findByText(/unsupported file extension/i)).toBeInTheDocument();
  });

  it('explains backend policy when a user submits a media URL', async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <Routes>
        <Route path="/recognize" element={<RecognizePage />} />
      </Routes>,
      { initialEntries: ['/recognize?mode=url'] },
    );

    const urlInput = screen.getByLabelText(/public media url/i);
    await user.type(urlInput, 'https://example.com/song.mp3');
    await user.click(screen.getByRole('button', { name: /validate url support/i }));

    expect(await screen.findByText(/server-side external url download is not enabled/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /switch to file upload/i })).toBeInTheDocument();
  });

  it('uploads audio, runs direct process + recognition, and navigates to result page', async () => {
    const uploadSpy = vi.spyOn(mediaService, 'upload').mockResolvedValue({
      id: 'media-1',
      original_filename: 'demo-clip.mp3',
      media_type: 'audio',
      mime_type: 'audio/mpeg',
      file_size: 2048,
      file_extension: '.mp3',
      sha256_checksum: 'abc',
      upload_status: 'uploaded',
      duration_seconds: 42,
      sample_rate: null,
      channels: null,
      audio_codec: null,
      processed_file_size: null,
      processing_error_code: null,
      processed_at: null,
      preprocessed_file_size: null,
      trim_offset_seconds: null,
      preprocessing_metadata: null,
      created_at: '2026-01-01T00:00:00Z',
    });
    const processSpy = vi.spyOn(mediaService, 'process').mockResolvedValue({
      id: 'media-1',
      original_filename: 'demo-clip.mp3',
      media_type: 'audio',
      upload_status: 'processed',
      duration_seconds: 42,
      sample_rate: 16000,
      channels: 1,
      audio_codec: 'pcm_s16le',
      processed_file_size: 4096,
      processed_at: '2026-01-01T00:00:05Z',
      reencoded: false,
    });
    const recognizeSpy = vi.spyOn(recognitionService, 'recognizeMedia').mockResolvedValue({
      id: 'rec-42',
      media_file_id: 'media-1',
      input_type: 'audio',
      original_filename: 'demo-clip.mp3',
      status: 'matched',
      provider: 'audd',
      duration: 42,
      total_segments: 2,
      processed_segments: 2,
      failed_segments: 0,
      skipped_segments: 0,
      analysis_metadata: null,
      error_code: null,
      error_message: null,
      recognized_at: '2026-01-01T00:00:10Z',
      created_at: '2026-01-01T00:00:08Z',
      updated_at: '2026-01-01T00:00:10Z',
      matches: [],
    });
    const jobCreateSpy = vi.spyOn(jobsService, 'create');

    const user = userEvent.setup();
    renderWithProviders(
      <Routes>
        <Route path="/recognize" element={<RecognizePage />} />
        <Route path="/recognitions/:recognitionId" element={<div>Result Screen rec-42</div>} />
      </Routes>,
      { initialEntries: ['/recognize'] },
    );

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const validFile = new File([new Uint8Array(2048)], 'demo-clip.mp3', { type: 'audio/mpeg' });
    fireEvent.change(fileInput, { target: { files: [validFile] } });

    expect(await screen.findByText('demo-clip.mp3')).toBeInTheDocument();

    const modeSelect = screen.getByLabelText(/pipeline execution mode/i);
    await user.selectOptions(modeSelect, 'direct');
    await user.click(screen.getByRole('button', { name: /start recognition/i }));

    await waitFor(() => {
      expect(uploadSpy).toHaveBeenCalledTimes(1);
      expect(processSpy).toHaveBeenCalledWith('media-1');
      expect(recognizeSpy).toHaveBeenCalledWith('media-1');
    });
    expect(jobCreateSpy).not.toHaveBeenCalled();
    expect(await screen.findByText('Result Screen rec-42')).toBeInTheDocument();
  });
});
