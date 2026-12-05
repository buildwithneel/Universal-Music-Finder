import { useState } from 'react';
import { Disc3 } from 'lucide-react';
import { cn } from '@/utils/format';

export function SongArtwork({
  url,
  title,
  size = 'md',
}: {
  url: string | null | undefined;
  title: string;
  size?: 'sm' | 'md' | 'lg';
}) {
  const [errored, setErrored] = useState(false);

  const dims =
    size === 'sm' ? 'h-10 w-10 rounded-lg' : size === 'lg' ? 'h-16 w-16 rounded-2xl' : 'h-12 w-12 rounded-xl';

  if (!url || errored) {
    return (
      <div
        className={cn(
          'flex shrink-0 items-center justify-center border border-slate-200 bg-slate-100 text-slate-400',
          dims,
        )}
        aria-hidden="true"
      >
        <Disc3 className={size === 'lg' ? 'h-7 w-7' : 'h-5 w-5'} />
      </div>
    );
  }

  const px = size === 'sm' ? 40 : size === 'lg' ? 64 : 48;

  return (
    <img
      src={url}
      alt={`${title} cover artwork`}
      width={px}
      height={px}
      loading="lazy"
      decoding="async"
      onError={() => setErrored(true)}
      className={cn('shrink-0 border border-slate-200 object-cover', dims)}
    />
  );
}
