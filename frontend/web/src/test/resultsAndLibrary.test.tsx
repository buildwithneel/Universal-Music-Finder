import { describe, expect, it, vi } from 'vitest';
import { Route, Routes } from 'react-router-dom';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RecognitionResultPage } from '@/pages/app/RecognitionResultPage';
import { HistoryPage } from '@/pages/app/HistoryPage';
import { FavoritesPage } from '@/pages/app/FavoritesPage';
import { favoritesService, historyService } from '@/services/catalogService';
import { renderWithProviders } from '@/test/testUtils';

describe('RecognitionResultPage, HistoryPage, and FavoritesPage', () => {
  it('renders multiple matched songs, timestamps, approximate segments, and toggles favorites', async () => {
    vi.spyOn(historyService, 'getById').mockResolvedValue({
      id: 'rec-99',
      media_file_id: 'm1',
      input_type: 'video',
      original_filename: 'festival-set.mp4',
      status: 'matched',
      provider: 'audd',
      duration: 120,
      total_segments: 3,
      processed_segments: 3,
      failed_segments: 0,
      skipped_segments: 0,
      analysis_metadata: null,
      error_code: null,
      error_message: null,
      recognized_at: '2026-01-01T12:01:00Z',
      created_at: '2026-01-01T12:00:00Z',
      updated_at: '2026-01-01T12:01:00Z',
      matches: [
        {
          id: 'match-1',
          provider: 'audd',
          provider_track_id: 'audd-1',
          timecode: '00:10',
          confidence: 96,
          start_time: 10,
          end_time: 40,
          segment_start_time: 0,
          segment_end_time: 45,
          external_metadata: null,
          created_at: '2026-01-01T12:00:30Z',
          song: {
            id: 'song-1',
            title: 'Midnight Signal',
            artist: 'Neel & The Waves',
            album: 'Night Drive',
            release_date: '2025-05-01',
            duration_ms: 215000,
            label: 'Signal Records',
            isrc: 'USABC2500001',
            spotify_url: 'https://open.spotify.com/track/1',
            apple_music_url: null,
            youtube_url: null,
            song_link: null,
            artwork_url: null,
            metadata_source: 'spotify',
            created_at: '2026-01-01T12:00:30Z',
          },
        },
        {
          id: 'match-2',
          provider: 'acrcloud',
          provider_track_id: 'acr-2',
          timecode: '01:05',
          confidence: 88,
          start_time: 65,
          end_time: null,
          segment_start_time: 60,
          segment_end_time: 90,
          external_metadata: null,
          created_at: '2026-01-01T12:00:45Z',
          song: {
            id: 'song-2',
            title: 'Solar Echoes',
            artist: 'Horizon Synth',
            album: null,
            release_date: null,
            duration_ms: null,
            label: null,
            isrc: null,
            spotify_url: null,
            apple_music_url: 'https://music.apple.com/track/2',
            youtube_url: null,
            song_link: null,
            artwork_url: null,
            metadata_source: 'acrcloud',
            created_at: '2026-01-01T12:00:45Z',
          },
        },
      ],
    });

    vi.spyOn(favoritesService, 'list').mockResolvedValue({
      items: [],
      total: 0,
      limit: 100,
      offset: 0,
      page: 1,
      total_pages: 1,
      has_more: false,
    });
    const addFavSpy = vi.spyOn(favoritesService, 'add').mockResolvedValue({
      id: 'fav-1',
      song_id: 'song-1',
      recognition_id: 'rec-99',
      notes: null,
      song_available: true,
      song_snapshot: null,
      song: null,
      created_at: '2026-01-01T12:05:00Z',
    });

    const user = userEvent.setup();
    renderWithProviders(
      <Routes>
        <Route path="/recognitions/:recognitionId" element={<RecognitionResultPage />} />
      </Routes>,
      { initialEntries: ['/recognitions/rec-99'] },
    );

    expect(await screen.findByText('Midnight Signal')).toBeInTheDocument();
    expect(screen.getByText('Solar Echoes')).toBeInTheDocument();
    expect(screen.getByText('00:10 – 00:40')).toBeInTheDocument();
    expect(screen.getByText('01:05')).toBeInTheDocument();
    expect(screen.getByText(/Analyzed segment: 01:00 – 01:30/)).toBeInTheDocument();

    const favButtons = screen.getAllByRole('button', { name: /^favorite$/i });
    await user.click(favButtons[0]);

    await waitFor(() => {
      expect(addFavSpy).toHaveBeenCalledWith({
        song_id: 'song-1',
        recognition_id: 'rec-99',
      });
    });
  });

  it('renders empty state cleanly on HistoryPage', async () => {
    vi.spyOn(historyService, 'list').mockResolvedValue({
      items: [],
      total: 0,
      limit: 10,
      offset: 0,
      page: 1,
      total_pages: 1,
      has_more: false,
    });

    renderWithProviders(
      <Routes>
        <Route path="/history" element={<HistoryPage />} />
      </Routes>,
      { initialEntries: ['/history'] },
    );

    expect(await screen.findByText(/no recognition records found/i)).toBeInTheDocument();
  });

  it('handles deleted song snapshots and removes favorites on FavoritesPage', async () => {
    vi.spyOn(favoritesService, 'list').mockResolvedValue({
      items: [
        {
          id: 'fav-archived',
          song_id: null,
          recognition_id: null,
          notes: null,
          song_available: false,
          song: null,
          song_snapshot: {
            title: 'Archived Track',
            artist: 'Past Artist',
            album: 'Lost Tape',
          },
          created_at: '2026-01-01T10:00:00Z',
        },
      ],
      total: 1,
      limit: 12,
      offset: 0,
      page: 1,
      total_pages: 1,
      has_more: false,
    });
    const removeSpy = vi.spyOn(favoritesService, 'remove').mockResolvedValue({
      id: 'fav-archived',
      message: 'Favorite removed',
    });

    const user = userEvent.setup();
    renderWithProviders(
      <Routes>
        <Route path="/favorites" element={<FavoritesPage />} />
      </Routes>,
      { initialEntries: ['/favorites'] },
    );

    expect(await screen.findByText('Archived Track')).toBeInTheDocument();
    expect(screen.getByText(/catalog unavailable/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /remove archived track from favorites/i }));
    await waitFor(() => {
      expect(removeSpy).toHaveBeenCalledWith('fav-archived');
    });
  });
});
