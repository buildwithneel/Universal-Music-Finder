"""Provider registry resolving configured recognition providers."""

from app.config import Settings
from app.recognition.base import MusicRecognitionProvider
from app.recognition.providers.acrcloud import ACRCloudProvider
from app.recognition.providers.audd import AudDProvider


class ProviderRegistry:
    """Registry holding pluggable music recognition providers by name."""

    def __init__(self, providers: dict[str, MusicRecognitionProvider]) -> None:
        self._providers = dict(providers)

    def get(self, name: str) -> MusicRecognitionProvider | None:
        """Return a registered provider by canonical name."""
        return self._providers.get(name.strip().lower())

    def get_ordered_candidates(
        self,
        *,
        primary_name: str,
        secondary_name: str | None,
        fallback_enabled: bool,
    ) -> list[MusicRecognitionProvider]:
        """Return ordered providers to try based on primary/secondary/fallback settings."""
        candidates: list[MusicRecognitionProvider] = []
        primary = self.get(primary_name)
        if primary is not None:
            candidates.append(primary)

        if fallback_enabled and secondary_name:
            secondary = self.get(secondary_name)
            if secondary is not None and secondary.name != (primary.name if primary else ""):
                candidates.append(secondary)

        return candidates


def create_provider_registry(settings: Settings) -> ProviderRegistry:
    """Construct the default provider registry from application settings."""
    return ProviderRegistry(
        {
            "audd": AudDProvider(settings),
            "acrcloud": ACRCloudProvider(settings),
        }
    )
