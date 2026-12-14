"""Lazy reverse projection from a Sync unit's frozen endpoint evidence."""

from collections.abc import Callable

from dotman.capture import BUILTIN_PATCH_CAPTURE, CaptureError, apply_review_patch
from dotman.command_runtime import CommandRuntime
from dotman.projection import ProjectedView, TargetMetadata, project_file_view
from dotman.sync_base_store import FilePresent, Missing, DirectoryChildPresent, SyncBasePayload
from dotman.sync_observation import Observation


def capture_observation(
    observation: Observation,
    *,
    metadata: TargetMetadata,
    context: dict,
    command_runtime: CommandRuntime,
    reuse_comparison: bool = True,
    validated_render: Callable[[SyncBasePayload, SyncBasePayload, tuple[str, ...]], None] | None = None,
) -> tuple[SyncBasePayload, tuple[str, ...]]:
    """The captured repository payload and the warnings its provider runs declared."""
    if isinstance(observation.live, Missing):
        return Missing(), ()
    if observation.live is None or observation.repository is None:
        raise ValueError("Capture requires frozen endpoints")
    # A configured Capture comparison already produced this exact projection
    # during Observation; reviewing it must not run the provider a second time.
    if observation.compare_live == "capture" and reuse_comparison:
        if observation.comparison_live is None:
            raise ValueError("Capture comparison evidence is missing")
        # Observation already reported this run's warnings.
        return observation.comparison_live, ()

    def project(repository, view, *, repo_side, repository_is_proposal) -> ProjectedView:
        return project_file_view(
            command_runtime, metadata=metadata, context=context,
            repository=repository, live=observation.live.content,
            view=view, repo_side=repo_side, repository_is_proposal=repository_is_proposal,
        )

    repository = (
        observation.repository.content
        if isinstance(observation.repository, (FilePresent, DirectoryChildPresent)) else None
    )
    if metadata.capture_command == BUILTIN_PATCH_CAPTURE:
        if not all(isinstance(state, (FilePresent, DirectoryChildPresent)) for state in (
            observation.repository, observation.comparison_repository,
            observation.comparison_live,
        )):
            raise CaptureError(observation.repository_path, "patch Capture requires present repository and comparison states")
        candidate = apply_review_patch(
            repository, observation.comparison_repository.content,
            observation.comparison_live.content,
            command_runtime=command_runtime,
            protect_template_syntax=metadata.render_command == "jinja",
            repo_path=observation.repository_path,
        )
        validation = project(candidate, observation.compare_repo, repo_side=True, repository_is_proposal=True)
        if validation.content != observation.comparison_live.content:
            raise CaptureError(observation.repository_path, "captured bytes do not match the review live bytes")
        payload = (DirectoryChildPresent(candidate, observation.live.executable)
                   if isinstance(observation.live, DirectoryChildPresent) else FilePresent(candidate))
        if observation.compare_repo == "render" and validated_render is not None:
            # Patch validation is required work; retain its forward result so
            # optional checkpoint qualification never reruns a volatile Render.
            outcome = (DirectoryChildPresent(observation.comparison_live.content, payload.executable)
                       if isinstance(payload, DirectoryChildPresent)
                       else FilePresent(observation.comparison_live.content))
            validated_render(payload, outcome, validation.warnings)
        return payload, validation.warnings
    captured = project(repository, "capture", repo_side=False, repository_is_proposal=False)
    return Missing() if captured.content is None else (
        DirectoryChildPresent(captured.content, observation.live.executable)
        if isinstance(observation.live, DirectoryChildPresent) else FilePresent(captured.content)
    ), captured.warnings
