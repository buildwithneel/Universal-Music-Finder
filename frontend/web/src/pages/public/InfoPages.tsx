import { Link } from 'react-router-dom';
import { Card, CardContent } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';

export function AboutPage() {
  return (
    <div className="mx-auto max-w-4xl px-4 py-12 sm:px-6 lg:px-8">
      <h1 className="text-3xl font-bold tracking-tight text-slate-900">About Universal Music Finder</h1>
      <p className="mt-4 text-base leading-relaxed text-slate-600">
        Universal Music Finder is a multi-segment music recognition web application backed by a Python
        FastAPI architecture. Instead of sampling only a single intro clip, it normalizes uploaded audio
        or video streams and slices them into configurable overlapping timeline windows so longer
        recordings can reveal multiple songs and exact intervals.
      </p>
      <div className="mt-8 grid gap-6 sm:grid-cols-2">
        <Card>
          <CardContent>
            <h2 className="text-base font-semibold text-slate-900">Backend Stack</h2>
            <p className="mt-2 text-sm text-slate-600">
              FastAPI, SQLAlchemy 2.0, PostgreSQL, Redis, Celery background workers, FFmpeg audio
              extraction, and PyTorch/torchaudio ML classification & embedding extraction.
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent>
            <h2 className="text-base font-semibold text-slate-900">Recognition & Catalog Partners</h2>
            <p className="mt-2 text-sm text-slate-600">
              Supports AudD and ACRCloud recognition APIs alongside catalog enrichment through
              MusicBrainz, Spotify Web API, and iTunes Search / Apple Music catalog links.
            </p>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export function FaqPage() {
  const items = [
    {
      q: 'Which audio and video formats can I upload?',
      a: 'Audio: .mp3, .wav, .m4a, .aac, .flac, .ogg. Video: .mp4, .mov, .mkv, .webm. Files are verified by magic-byte signatures as well as extension.',
    },
    {
      q: 'Why does a song show approximate segment boundaries?',
      a: 'When a recognition provider returns a segment match without a granular timecode inside that window, the frontend displays the analyzed segment window and notes that boundaries are segment-level.',
    },
    {
      q: 'Can I save or bookmark detected tracks?',
      a: 'Yes. On any recognition result page you can favorite detected tracks. Favorites store a metadata snapshot so your list remains readable even if a catalog entry is unavailable.',
    },
    {
      q: 'Why are some URL sources rejected or unavailable?',
      a: 'Protected streams, DRM content, and authenticated social media links are never bypassed. When server-side URL processing is unavailable, upload the media file directly.',
    },
  ];
  return (
    <div className="mx-auto max-w-4xl px-4 py-12 sm:px-6 lg:px-8">
      <h1 className="text-3xl font-bold tracking-tight text-slate-900">Frequently Asked Questions</h1>
      <div className="mt-8 space-y-4">
        {items.map((item) => (
          <Card key={item.q}>
            <CardContent>
              <h2 className="text-base font-semibold text-slate-900">{item.q}</h2>
              <p className="mt-2 text-sm text-slate-600">{item.a}</p>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}

export function ContactPage() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-12 sm:px-6 lg:px-8">
      <h1 className="text-3xl font-bold tracking-tight text-slate-900">Contact & Support</h1>
      <Card className="mt-6">
        <CardContent className="space-y-4">
          <p className="text-sm text-slate-600">
            Universal Music Finder is an open-source software project. For bug reports, API questions,
            or deployment troubleshooting, please use the repository issue tracker or consult the setup
            documentation.
          </p>
          <div className="flex flex-wrap gap-3">
            <Link to="/faq">
              <Button variant="outline">Browse FAQ</Button>
            </Link>
            <Link to="/recognize">
              <Button>Launch Recognition Workspace</Button>
            </Link>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

export function PrivacyPage() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-12 sm:px-6 lg:px-8">
      <h1 className="text-3xl font-bold tracking-tight text-slate-900">Privacy Policy</h1>
      <div className="mt-6 space-y-4 text-sm leading-relaxed text-slate-600">
        <p>
          Uploaded audio/video files, recognition results, jobs, and favorites are associated strictly
          with your authenticated account and isolated via backend ownership checks.
        </p>
        <p>
          Passwords are hashed using Argon2 prior to storage, refresh tokens are stored as SHA-256
          digests for rotation and reuse detection, and uploaded user media is excluded from
          recognition evaluation datasets.
        </p>
        <p>
          Access tokens remain in memory during browser sessions. Refresh tokens are stored in browser
          session storage by default unless you choose persistent sign-in.
        </p>
      </div>
    </div>
  );
}

export function TermsPage() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-12 sm:px-6 lg:px-8">
      <h1 className="text-3xl font-bold tracking-tight text-slate-900">Terms of Service</h1>
      <div className="mt-6 space-y-4 text-sm leading-relaxed text-slate-600">
        <p>
          You are responsible for ensuring you hold permission or legal authorization to upload and
          analyze media submitted to Universal Music Finder.
        </p>
        <p>
          Do not use the service to circumvent digital rights management (DRM), platform
          authentication gates, or rate limits. Automated requests are governed by backend API rate
          limiting.
        </p>
      </div>
    </div>
  );
}
