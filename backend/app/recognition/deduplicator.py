"""Timeline mapping and deduplication for multi-segment music recognition."""

from dataclasses import replace

from app.audio.segmenter import AudioSegmentSpec
from app.recognition.schemas import NormalizedTrackMatch


def canonical_track_key(match: NormalizedTrackMatch) -> tuple[str, ...]:
    """Return a normalized song identity key using ISRC or (title, artist)."""
    if match.isrc and match.isrc.strip():
        return ("isrc", match.isrc.strip().upper())
    return (
        "title_artist",
        match.title.strip().lower(),
        match.artist.strip().lower(),
    )


def map_match_to_segment_timeline(
    match: NormalizedTrackMatch,
    segment: AudioSegmentSpec,
) -> NormalizedTrackMatch:
    """Map a provider match onto the absolute media timeline while preserving provider timecodes."""
    # Map relative within-clip offsets (< segment duration) onto the absolute timeline;
    # track-level timecodes (>= segment duration) stay anchored at segment.start_time
    # with the provider-reported timecode preserved separately.
    if 0.0 <= match.start_time < segment.duration_seconds:
        abs_start = round(segment.start_time + match.start_time, 3)
    else:
        abs_start = segment.start_time

    if (
        match.end_time is not None
        and match.end_time > match.start_time
        and match.end_time <= segment.duration_seconds
    ):
        abs_end = round(min(segment.end_time, segment.start_time + match.end_time), 3)
    else:
        abs_end = segment.end_time

    abs_end = max(abs_start, abs_end)

    preserved_timecode = match.timecode
    if preserved_timecode is None and match.start_time > 0:
        preserved_timecode = f"{match.start_time:.2f}s"

    return replace(
        match,
        start_time=abs_start,
        end_time=abs_end,
        segment_start_time=segment.start_time,
        segment_end_time=segment.end_time,
        timecode=preserved_timecode,
    )


def _merge_track_pair(
    first: NormalizedTrackMatch,
    second: NormalizedTrackMatch,
) -> NormalizedTrackMatch:
    """Merge two overlapping or contiguous matches of the same song."""
    merged_start = min(first.start_time, second.start_time)
    first_end = first.end_time if first.end_time is not None else first.start_time
    second_end = second.end_time if second.end_time is not None else second.start_time
    merged_end = max(first_end, second_end)

    seg_starts = [s for s in (first.segment_start_time, second.segment_start_time) if s is not None]
    seg_ends = [e for e in (first.segment_end_time, second.segment_end_time) if e is not None]

    confidences = [c for c in (first.confidence, second.confidence) if c is not None]
    merged_confidence = max(confidences) if confidences else None

    merged_metadata = dict(second.provider_metadata)
    merged_metadata.update(first.provider_metadata)

    return NormalizedTrackMatch(
        title=first.title,
        artist=first.artist,
        provider=first.provider,
        album=first.album or second.album,
        release_date=first.release_date or second.release_date,
        label=first.label or second.label,
        isrc=first.isrc or second.isrc,
        timecode=first.timecode or second.timecode,
        start_time=merged_start,
        end_time=merged_end,
        segment_start_time=min(seg_starts) if seg_starts else None,
        segment_end_time=max(seg_ends) if seg_ends else None,
        confidence=merged_confidence,
        provider_track_id=first.provider_track_id or second.provider_track_id,
        artwork_url=first.artwork_url or second.artwork_url,
        spotify_url=first.spotify_url or second.spotify_url,
        apple_music_url=first.apple_music_url or second.apple_music_url,
        youtube_url=first.youtube_url or second.youtube_url,
        song_link=first.song_link or second.song_link,
        provider_metadata=merged_metadata,
    )


def deduplicate_matches(
    matches: list[NormalizedTrackMatch],
    *,
    merge_gap_seconds: float = 5.0,
) -> list[NormalizedTrackMatch]:
    """Deduplicate overlapping/contiguous matches while preserving distinct repeated occurrences."""
    if not matches:
        return []

    ordered = sorted(
        matches,
        key=lambda m: (
            m.start_time,
            m.end_time if m.end_time is not None else m.start_time,
        ),
    )

    deduped: list[NormalizedTrackMatch] = []
    for candidate in ordered:
        candidate_key = canonical_track_key(candidate)
        if not deduped:
            deduped.append(candidate)
            continue

        # Only merge with the immediately preceding track if it is the same song
        # (if a different song occurred in between, keep as a distinct occurrence).
        last = deduped[-1]
        if canonical_track_key(last) == candidate_key:
            last_end = last.end_time if last.end_time is not None else last.start_time
            if candidate.start_time <= last_end + merge_gap_seconds:
                deduped[-1] = _merge_track_pair(last, candidate)
                continue

        deduped.append(candidate)

    return deduped
