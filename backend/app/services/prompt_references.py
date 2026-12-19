"""Guard provider-specific prompt tags before any new paid work."""
import re


def validate_video_prompt_tags(prompt: str, config: dict) -> None:
    tags = list(dict.fromkeys(re.findall(r"@(Image|Element)\d+\b", prompt or "")))
    mode = config.get("fal_kling_mode")
    unsupported = [tag for tag in tags if (tag == "Image" and mode != "o3") or (tag == "Element" and mode not in ("o3", "v3"))]
    if unsupported:
        notation = ", ".join(f"@{tag}N" for tag in unsupported)
        raise RuntimeError(
            f"Review the video prompt: {notation} is Kling reference notation and is not connected for "
            f"{config.get('name', 'the selected model')}. Replace these tags with character/location names "
            "and review this model's reference inputs before generating."
        )
