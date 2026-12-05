import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  AudioLines,
  ChevronDown,
  Clock,
  Disc3,
  FileAudio,
  Heart,
  Layers,
  Link2,
  ShieldCheck,
  Sparkles,
  Upload,
} from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardContent } from '@/components/ui/Card';
import { useAuth } from '@/contexts/AuthContext';
import { SUPPORTED_AUDIO_EXTENSIONS, SUPPORTED_VIDEO_EXTENSIONS } from '@/utils/validation';

const SAMPLE_TIMELINE = [
  {
    title: 'Midnight City',
    artist: 'M83',
    album: "Hurry Up, We're Dreaming",
    window: '00:00 – 00:28',
    provider: 'audd',
  },
  {
    title: 'Instant Crush',
    artist: 'Daft Punk, Julian Casablancas',
    album: 'Random Access Memories',
    window: '00:29 – 01:04',
    provider: 'acrcloud',
  },
  {
    title: 'Midnight City',
    artist: 'M83',
    album: "Hurry Up, We're Dreaming",
    window: '01:05 – 01:22',
    provider: 'audd',
  },
];

const FAQS = [
  {
    q: 'Can Universal Music Finder detect multiple songs in one video or mix?',
    a: 'Yes. Long media is normalized to 16 kHz mono WAV and sliced into overlapping analysis windows so transitions and repeated occurrences are recorded separately in chronological order.',
  },
  {
    q: 'What happens when a social media or external URL is restricted?',
    a: 'Universal Music Finder never bypasses logins, paywalls, or DRM protections. When URL extraction is unsupported or unavailable on the server, you can upload downloaded audio or video files directly in a single click.',
  },
  {
    q: 'How are song links and metadata collected?',
    a: 'Matches returned by recognition providers are enriched asynchronously via MusicBrainz, Spotify Web API, and iTunes Search/Apple Music links when configured, without overwriting verified recognition data.',
  },
  {
    q: 'Does the backend skip silent or speech-only segments automatically?',
    a: 'Yes, when enabled and model weights are present, ML segment classification filters speech-only and silent windows while keeping music and mixed music+speech segments.',
  },
];

export function LandingPage() {
  const { isAuthenticated } = useAuth();
  const navigate = useNavigate();
  const [openFaq, setOpenFaq] = useState<number | null>(0);
  const [sampleUrl, setSampleUrl] = useState('');

  const handleEntry = (mode: 'upload' | 'url') => {
    const dest = mode === 'url' ? '/recognize?mode=url' : '/recognize';
    if (isAuthenticated) {
      navigate(dest);
    } else {
      navigate('/register', { state: { from: dest } });
    }
  };

  return (
    <div>
      {/* Hero */}
      <section className="border-b border-slate-200 bg-white">
        <div className="mx-auto max-w-7xl px-4 py-16 sm:px-6 sm:py-24 lg:px-8">
          <div className="grid items-center gap-12 lg:grid-cols-12">
            <div className="lg:col-span-7">
              <Badge variant="brand">Multi-Segment Acoustic Identification</Badge>
              <h1 className="mt-4 text-4xl font-extrabold tracking-tight text-slate-900 sm:text-5xl">
                Identify every song hidden inside your audio and video files.
              </h1>
              <p className="mt-5 max-w-2xl text-lg text-slate-600">
                Upload mixes, reels, podcasts, or video recordings. Universal Music Finder extracts
                and preprocesses audio, analyzes overlapping timeline windows, and returns each
                track with timestamps and catalog metadata.
              </p>

              <div className="mt-8 flex flex-wrap gap-3">
                <Button size="lg" onClick={() => handleEntry('upload')}>
                  <Upload className="h-4 w-4" aria-hidden="true" />
                  Upload Media to Recognize
                </Button>
                <Button variant="outline" size="lg" onClick={() => handleEntry('url')}>
                  <Link2 className="h-4 w-4" aria-hidden="true" />
                  Check URL Support
                </Button>
                {!isAuthenticated && (
                  <Button variant="ghost" size="lg" onClick={() => navigate('/login')}>
                    Sign In
                    <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  </Button>
                )}
              </div>

              {/* Quick URL Jump Bar */}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const q = sampleUrl.trim() ? `?mode=url&url=${encodeURIComponent(sampleUrl.trim())}` : '?mode=url';
                  navigate(isAuthenticated ? `/recognize${q}` : '/login', {
                    state: { from: `/recognize${q}` },
                  });
                }}
                className="mt-6 flex max-w-xl flex-col gap-2 sm:flex-row"
              >
                <input
                  type="url"
                  value={sampleUrl}
                  onChange={(e) => setSampleUrl(e.target.value)}
                  aria-label="Paste a public media link to inspect URL support"
                  placeholder="Paste a media URL (fallback upload available if restricted)…"
                  className="flex-1 rounded-xl border border-slate-300 bg-surface-page px-4 py-2.5 text-sm text-slate-900 placeholder:text-slate-400"
                />
                <Button type="submit" variant="secondary">
                  Continue
                </Button>
              </form>
            </div>

            {/* Illustrative Recognition Preview */}
            <div className="lg:col-span-5">
              <Card className="overflow-hidden border-slate-200 shadow-elevated">
                <div className="flex items-center justify-between border-b border-slate-100 bg-slate-900 px-5 py-3.5 text-white">
                  <div className="flex items-center gap-2">
                    <AudioLines className="h-4 w-4 text-signal-500" aria-hidden="true" />
                    <span className="text-sm font-semibold">Sample Recognition Timeline</span>
                  </div>
                  <Badge className="border-slate-700 bg-slate-800 text-slate-200">
                    Illustrative Example
                  </Badge>
                </div>
                <CardContent className="divide-y divide-slate-100 p-0">
                  {SAMPLE_TIMELINE.map((item, i) => (
                    <div key={i} className="flex items-center justify-between gap-3 px-5 py-4">
                      <div className="flex min-w-0 items-center gap-3">
                        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-50 text-brand-600">
                          <Disc3 className="h-5 w-5" aria-hidden="true" />
                        </div>
                        <div className="min-w-0">
                          <p className="truncate text-sm font-semibold text-slate-900">{item.title}</p>
                          <p className="truncate text-xs text-slate-500">
                            {item.artist} · {item.album}
                          </p>
                        </div>
                      </div>
                      <div className="text-right shrink-0">
                        <p className="font-mono text-xs font-semibold text-slate-800">
                          {item.window}
                        </p>
                        <p className="text-[11px] uppercase tracking-wider text-slate-400">
                          {item.provider}
                        </p>
                      </div>
                    </div>
                  ))}
                </CardContent>
              </Card>
            </div>
          </div>
        </div>
      </section>

      {/* How it works */}
      <section id="how-it-works" className="mx-auto max-w-7xl px-4 py-16 sm:px-6 lg:px-8">
        <div className="max-w-2xl">
          <h2 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
            How recognition works end-to-end
          </h2>
          <p className="mt-2 text-slate-600">
            Designed to keep original timelines intact from raw video upload to catalog metadata.
          </p>
        </div>

        <div className="mt-10 grid gap-6 md:grid-cols-3">
          {[
            {
              step: '01',
              title: 'Upload & Normalize',
              desc: 'Validated files are streamed safely to storage, extracted with FFmpeg to 16 kHz mono WAV, peak-normalized, and silence-trimmed with offset tracking.',
            },
            {
              step: '02',
              title: 'Segment & Identify',
              desc: 'Audio is split into overlapping windows with optional ML music/speech gating before querying AudD with automatic ACRCloud fallback.',
            },
            {
              step: '03',
              title: 'Timeline & Enrich',
              desc: 'Detected tracks are deduplicated without collapsing repeated plays, aligned to exact timestamps, and enriched asynchronously via catalog APIs.',
            },
          ].map((item) => (
            <Card key={item.step}>
              <CardContent>
                <span className="font-mono text-xs font-bold text-brand-600">STEP {item.step}</span>
                <h3 className="mt-2 text-lg font-semibold text-slate-900">{item.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-600">{item.desc}</p>
              </CardContent>
            </Card>
          ))}
        </div>
      </section>

      {/* Features */}
      <section id="features" className="border-y border-slate-200 bg-white py-16">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <h2 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
            Built for accuracy, visibility, and control
          </h2>
          <div className="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
            {[
              {
                icon: Layers,
                title: 'Multi-Song Timeline Detection',
                desc: 'Discover intro tracks, background songs, transitions, and repeated occurrences across longer recordings.',
              },
              {
                icon: Clock,
                title: 'Background Jobs & Live Progress',
                desc: 'Track asynchronous Celery + Redis execution step by step, with safe cancellation and deduplication.',
              },
              {
                icon: Sparkles,
                title: 'Metadata Enrichment',
                desc: 'Combines MusicBrainz, Spotify Web API, and Apple Music links using ISRC priority matching.',
              },
              {
                icon: Heart,
                title: 'Searchable History & Favorites',
                desc: 'Filter recognition runs by status, artist, title, or date and bookmark songs with provenance snapshots.',
              },
              {
                icon: ShieldCheck,
                title: 'Rate-Limited & Authenticated',
                desc: 'Argon2 authentication, rotating refresh tokens with reuse detection, and per-user data isolation.',
              },
              {
                icon: FileAudio,
                title: 'Transparent Limitations',
                desc: 'Clearly distinguishes approximate segment windows from provider timecodes and omits unsupported confidences.',
              },
            ].map((feat) => {
              const Icon = feat.icon;
              return (
                <div key={feat.title} className="rounded-2xl border border-slate-200 p-6">
                  <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-50 text-brand-600">
                    <Icon className="h-5 w-5" aria-hidden="true" />
                  </div>
                  <h3 className="mt-4 text-base font-semibold text-slate-900">{feat.title}</h3>
                  <p className="mt-1.5 text-sm text-slate-600">{feat.desc}</p>
                </div>
              );
            })}
          </div>
        </div>
      </section>

      {/* Supported Formats */}
      <section className="mx-auto max-w-7xl px-4 py-16 sm:px-6 lg:px-8">
        <div className="grid gap-6 md:grid-cols-2">
          <Card>
            <CardContent>
              <h3 className="text-lg font-semibold text-slate-900">Supported Upload Formats</h3>
              <p className="mt-1 text-sm text-slate-600">
                Direct uploads support magic-byte validated audio and video up to the backend limit
                (default 100 MB, 600s max duration).
              </p>
              <div className="mt-4 space-y-3">
                <div>
                  <span className="text-xs font-semibold uppercase text-slate-500">Audio</span>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {SUPPORTED_AUDIO_EXTENSIONS.map((ext) => (
                      <Badge key={ext} variant="brand">{ext}</Badge>
                    ))}
                  </div>
                </div>
                <div>
                  <span className="text-xs font-semibold uppercase text-slate-500">Video</span>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {SUPPORTED_VIDEO_EXTENSIONS.map((ext) => (
                      <Badge key={ext} variant="signal">{ext}</Badge>
                    ))}
                  </div>
                </div>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardContent>
              <h3 className="text-lg font-semibold text-slate-900">URL Source Policy & Upload Fallback</h3>
              <p className="mt-2 text-sm leading-relaxed text-slate-600">
                Public social platforms and streaming services often restrict direct unauthenticated
                downloading or protect streams with DRM. Universal Music Finder does not attempt to
                bypass authentication or access controls.
              </p>
              <p className="mt-3 text-sm leading-relaxed text-slate-600">
                When URL ingestion is unavailable on your backend deployment, export or download
                authorized media locally and use our drag-and-drop upload workflow instead.
              </p>
              <div className="mt-4">
                <Button variant="outline" size="sm" onClick={() => handleEntry('upload')}>
                  Use Direct File Upload
                </Button>
              </div>
            </CardContent>
          </Card>
        </div>
      </section>

      {/* FAQ */}
      <section className="border-t border-slate-200 bg-white py-16">
        <div className="mx-auto max-w-3xl px-4 sm:px-6 lg:px-8">
          <h2 className="text-2xl font-bold tracking-tight text-slate-900">
            Frequently Asked Questions
          </h2>
          <div className="mt-8 divide-y divide-slate-200 rounded-2xl border border-slate-200 bg-white">
            {FAQS.map((item, idx) => {
              const isOpen = openFaq === idx;
              return (
                <div key={item.q}>
                  <button
                    type="button"
                    aria-expanded={isOpen}
                    onClick={() => setOpenFaq(isOpen ? null : idx)}
                    className="flex w-full items-center justify-between px-6 py-4 text-left text-sm font-semibold text-slate-900 hover:bg-slate-50"
                  >
                    <span>{item.q}</span>
                    <ChevronDown
                      className={`h-4 w-4 text-slate-500 transition-transform ${isOpen ? 'rotate-180' : ''}`}
                      aria-hidden="true"
                    />
                  </button>
                  {isOpen && (
                    <div className="px-6 pb-4 text-sm leading-relaxed text-slate-600">{item.a}</div>
                  )}
                </div>
              );
            })}
          </div>
          <div className="mt-8 text-center">
            <Link to="/faq" className="text-sm font-medium text-brand-600 hover:text-brand-700">
              View all FAQs →
            </Link>
          </div>
        </div>
      </section>
    </div>
  );
}
