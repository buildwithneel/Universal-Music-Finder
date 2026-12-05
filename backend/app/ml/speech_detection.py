"""Speech activity and AudioSet ontology helpers shared across ML classifiers."""

from dataclasses import dataclass

from app.ml.feature_extraction import AcousticFeatureVector

# Canonical AudioSet ontology indices used by PANNs Cnn14 checkpoints.
AUDIOSET_SPEECH_CLASS_INDEX = 0
AUDIOSET_MUSIC_CLASS_INDEX = 137


@dataclass(frozen=True)
class AcousticActivityIndicators:
    """Interpretable signal indicators comparing sustained music vs transient speech cues."""

    speech_pause_cue: bool
    syllabic_modulation_cue: bool
    zcr_variability_cue: bool
    tonal_harmonic_cue: bool


def inspect_acoustic_activity(features: AcousticFeatureVector) -> AcousticActivityIndicators:
    """Evaluate interpretable acoustic cues separating speech cadences from sustained music."""
    return AcousticActivityIndicators(
        speech_pause_cue=features.low_energy_frame_ratio >= 0.22,
        syllabic_modulation_cue=features.modulation_4hz_ratio >= 0.25,
        zcr_variability_cue=features.zcr_std >= 0.035,
        tonal_harmonic_cue=(
            features.harmonic_steadiness >= 0.35
            and features.spectral_flatness_mean <= 0.15
        ),
    )
