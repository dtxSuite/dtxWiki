import json
import sqlite3
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import File, Request, Response, UploadFile, status
from sqlalchemy.exc import OperationalError

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    WorkspaceSessionFactoryDep,
    read_service_error_response,
)
from backend.api.media_errors import media_staging_error_response
from backend.api.middleware.request_body_limit import BodyLimit
from backend.api.rest_responses import upsert_rest_responses
from backend.api.workspace_routes.common import logger
from backend.app.errors import build_rest_error_response
from backend.app.settings import Settings
from backend.library_media.ports import LibraryLogicalQuotaExceededError
from backend.media.domain import MediaStagingError
from backend.media.ports import MediaInstallInProgressError
from backend.schemas.common import RESTErrorBody
from backend.schemas.read import LibraryItemDetailResponse
from backend.services.library_binary_registration import LibraryUploadPolicyChangedError
from backend.services.library_blob_storage import (
    LibraryBlobStorageError,
    LibraryBlobTooLargeError,
)
from backend.services.library_formats import (
    LibraryFormatError,
    normalize_library_filename,
)
from backend.services.library_ingest import (
    LibraryFileEmptyError,
    LibraryUploadIdempotencyConflictError,
)
from backend.services.read_errors import ReadServiceError
from backend.services.settings_service import (
    format_library_upload_limit,
    library_format_is_enabled,
    library_upload_limit_bytes,
    normalized_library_policy,
    settings_policy_revision,
)
from backend.services.tree_service import resolve_tree_parent
from backend.spi.conversion import ConversionLimits

LIBRARY_UPLOAD_OPERATION_HEADER = "X-DTX-Library-Upload-Operation-Id"
# Multipart framing around the file: boundaries, part headers (the filename
# included) and the optional parent_node_id field.
LIBRARY_UPLOAD_MULTIPART_OVERHEAD_BYTES = 1024 * 1024
LIBRARY_STORAGE_RETRY_AFTER_SECONDS = 1
TEXT_LIBRARY_EXTENSIONS = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
    ".csv": "csv",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
}


def library_upload_body_limit(settings: Settings) -> BodyLimit:
    """Pre-routing body bound for the two Library upload routes.

    The instance hard cap bounds every per-workspace and per-format limit, so
    a body larger than the cap plus multipart framing cannot be an acceptable
    upload; it is refused before multipart parsing and authentication.
    """

    cap = settings.library_upload_hard_cap_bytes
    return BodyLimit(
        limit_bytes=cap + LIBRARY_UPLOAD_MULTIPART_OVERHEAD_BYTES,
        error_code="library_upload_too_large",
        message=(
            f"Library uploads must be {format_library_upload_limit(cap)} or smaller."
        ),
        # Enforced before route parsing; no workspace-specific destination is known.
        extra={"limit_bytes": cap},
    )


_LIBRARY_UPLOAD_ERROR_RESPONSES = upsert_rest_responses(
    LibraryItemDetailResponse,
    "Idempotent replay of a previous upload operation.",
) | {
    413: {
        "model": RESTErrorBody,
        "description": "Library upload exceeds the effective file-size limit.",
    },
    503: {
        "model": RESTErrorBody,
        "description": "Library source storage is temporarily unavailable.",
    },
}


async def _register_library_upload(
    *,
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    session_factory: WorkspaceSessionFactoryDep,
    file: Annotated[UploadFile, File()],
    response: Response,
    request: Request,
    upload_operation_id: UUID | None,
    existing_item_id: UUID | None,
    parent_node_id: UUID | None,
):
    operation_id = upload_operation_id or uuid4()
    response.headers[LIBRARY_UPLOAD_OPERATION_HEADER] = str(operation_id)
    settings = svc.settings
    if settings is None or not settings.library_blob_ingest_enabled:
        return with_library_upload_operation(
            build_rest_error_response(
                error_code="library_blob_ingest_disabled",
                message="Library binary upload is disabled for this deployment.",
                status_code=503,
            ),
            operation_id,
        )
    upload_stage = "library_upload_preflight"
    try:
        original_filename = normalize_library_filename(file.filename or "upload")
        with session_factory() as session:
            workspace = svc.workspace_read.get_workspace(session, workspace_id)
            if parent_node_id is not None:
                # Validate an explicit placement before reading or publishing
                # attacker-controlled bytes. Registration repeats this check
                # inside its write transaction, while this preflight prevents
                # an invalid parent from amplifying orphaned
                # content-addressed blobs. Only the new-item endpoint ever
                # passes a parent_node_id -- an existing item already has one.
                resolve_tree_parent(
                    session=session,
                    workspace_id=workspace_id,
                    section="library",
                    parent_id=parent_node_id,
                    default_parent_slug="library",
                )
            policy = normalized_library_policy(
                workspace.library_policy,
                family_policy=svc.library_family_policy,
            )
            policy_revision = settings_policy_revision("library", policy)
            builtin_descriptor_overrides = (
                svc.library_family_policy.builtin_descriptor_overrides(
                    policy["builtin_format_overrides"]
                )
            )
            custom_descriptors = svc.library_family_policy.custom_descriptors(
                policy["custom_formats"],
                builtin_format_overrides=policy["builtin_format_overrides"],
            )
    except LibraryFormatError as exc:
        return with_library_upload_operation(
            build_rest_error_response(
                error_code=exc.code,
                message=exc.safe_message,
                status_code=422,
            ),
            operation_id,
        )
    except ReadServiceError as exc:
        return with_library_upload_operation(
            read_service_error_response(exc), operation_id
        )
    except OperationalError as exc:
        if not is_transient_library_database_error(exc):
            raise
        return library_storage_temporarily_unavailable_response(
            request=request,
            operation_id=operation_id,
            stage=upload_stage,
        )
    except OSError:
        return library_storage_temporarily_unavailable_response(
            request=request,
            operation_id=operation_id,
            stage=upload_stage,
        )
    upload_limit = settings.library_upload_hard_cap_bytes
    all_descriptors = (
        *svc.library_format_registry.descriptors(
            builtin_descriptor_overrides=builtin_descriptor_overrides
        ),
        *custom_descriptors,
    )
    format_limits = {
        descriptor.format_id: library_upload_limit_bytes(
            policy,
            format_id=descriptor.format_id,
            instance_hard_cap_bytes=settings.library_upload_hard_cap_bytes,
            family_policy=svc.library_family_policy,
        )
        for descriptor in all_descriptors
    }
    enabled_formats = frozenset(
        descriptor.format_id
        for descriptor in all_descriptors
        if library_format_is_enabled(
            policy,
            descriptor.format_id,
            family_policy=svc.library_family_policy,
        )
    )
    converter_formats = (
        frozenset(svc.library_converter_registry.ready_formats())
        if settings.library_conversion_enabled
        else frozenset()
    )
    converter_max_bytes = {
        descriptor.format_id: svc.library_converter_registry.ready_input_limit(
            descriptor.format_id
        )
        for descriptor in all_descriptors
    }
    try:
        upload_stage = "library_source_admission"
        with session_factory.begin() as session:
            locked_policy: dict | None = None

            def ensure_source_capacity(detection, digest: str, byte_size: int) -> None:
                nonlocal locked_policy
                locked_policy = (
                    svc.library_binary_registration.ensure_source_quota_capacity(
                        session=session,
                        workspace_id=workspace_id,
                        existing_item_id=existing_item_id,
                        upload_operation_id=operation_id,
                        sha256=digest,
                        byte_size=byte_size,
                        expected_policy_revision=policy_revision,
                    )
                )

            accepted = await svc.library_upload_admission_for_session(
                session, workspace_id
            ).admit(
                file,
                workspace_id=workspace_id,
                filename=original_filename,
                declared_media_type=file.content_type,
                max_bytes=upload_limit,
                enabled_formats=enabled_formats,
                converter_formats=converter_formats,
                allow_store_without_converter=policy["allow_store_without_converter"],
                format_max_bytes=format_limits,
                converter_max_bytes=converter_max_bytes,
                custom_descriptors=custom_descriptors,
                builtin_descriptor_overrides=builtin_descriptor_overrides,
                actor_kind=actor.actor_kind,
                actor_id=actor.actor_id,
                upload_operation_id=operation_id,
                upload_parent_node_id=parent_node_id,
                existing_item_id=existing_item_id,
                before_install=ensure_source_capacity,
            )
            if locked_policy is None:
                raise RuntimeError("Library upload admission skipped policy locking")
            detected_limit = format_limits[accepted.descriptor.format_id]
            converter_limit = converter_max_bytes.get(accepted.descriptor.format_id)
            limits = ConversionLimits(
                max_input_bytes=(
                    min(detected_limit, converter_limit)
                    if converter_limit is not None
                    else detected_limit
                ),
                max_output_bytes=settings.library_conversion_max_output_bytes,
                max_asset_bytes=settings.library_conversion_max_asset_bytes,
                timeout_seconds=settings.library_conversion_timeout_seconds,
            )
            registration = svc.library_binary_registration.register(
                session=session,
                workspace_id=workspace_id,
                accepted=accepted,
                workspace_policy=locked_policy,
                limits=limits,
                actor_kind=actor.actor_kind,
                actor_id=actor.actor_id,
                upload_operation_id=operation_id,
                existing_item_id=existing_item_id,
                parent_node_id=parent_node_id,
                schedule_optional_processing=False,
            )
            library_item_id = registration.library_item.id
            version_id = registration.version.id
            created_library_item = registration.created_library_item
            created_version = registration.created_version

        # 201 whenever this call actually created something new (a new item,
        # a new version, or both). A pure replay -- same operation id or same
        # content hash on the same item, nothing new created -- is 200.
        if not created_library_item and not created_version:
            response.status_code = 200

        upload_stage = "library_conversion_schedule"
        try:
            with session_factory.begin() as session:
                svc.library_binary_registration.schedule_conversion(
                    session=session,
                    workspace_id=workspace_id,
                    version_id=version_id,
                    workspace_policy=locked_policy,
                    limits=limits,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    allow_conversion=accepted.processing_disposition == "queued",
                )
        except Exception:
            logger.exception(
                "Library optional conversion scheduling failed",
                extra={
                    "stage": "library_conversion_schedule",
                    "safe_error_code": "library_conversion_schedule_failed",
                },
            )

        upload_stage = "library_preview_schedule"
        try:
            with session_factory.begin() as session:
                svc.library_binary_registration.schedule_preview(
                    session=session,
                    workspace_id=workspace_id,
                    version_id=version_id,
                    limits=limits,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                )
        except Exception:
            logger.exception(
                "Library optional Preview scheduling failed",
                extra={
                    "stage": "library_preview_schedule",
                    "safe_error_code": "library_preview_schedule_failed",
                },
            )

        upload_stage = "library_detail_projection"
        with session_factory() as session:
            return {
                "data": svc.domain_read.get_library_item(
                    session=session,
                    workspace_id=workspace_id,
                    library_item_id=library_item_id,
                    actor=actor,
                )
            }
    except LibraryFileEmptyError as exc:
        return with_library_upload_operation(
            build_rest_error_response(
                error_code=exc.error_code,
                message=exc.safe_message,
                status_code=422,
            ),
            operation_id,
        )
    except LibraryUploadIdempotencyConflictError as exc:
        return with_library_upload_operation(
            build_rest_error_response(
                error_code=exc.error_code,
                message=exc.safe_message,
                status_code=409,
            ),
            operation_id,
        )
    except LibraryBlobTooLargeError as exc:
        return with_library_upload_operation(
            build_rest_error_response(
                error_code="library_upload_too_large",
                message=(
                    "Library uploads must be "
                    f"{format_library_upload_limit(exc.limit_bytes)} or smaller."
                ),
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                extra={
                    "limit_bytes": exc.limit_bytes,
                    "settings_link": (
                        f"/workspaces/{workspace_id}/settings?section=library"
                    ),
                },
            ),
            operation_id,
        )
    except LibraryFormatError as exc:
        return with_library_upload_operation(
            build_rest_error_response(
                error_code=exc.code,
                message=exc.safe_message,
                status_code=422,
            ),
            operation_id,
        )
    except LibraryBlobStorageError:
        return library_storage_temporarily_unavailable_response(
            request=request,
            operation_id=operation_id,
            stage=upload_stage,
        )
    except MediaInstallInProgressError:
        return library_storage_temporarily_unavailable_response(
            request=request,
            operation_id=operation_id,
            stage=upload_stage,
        )
    except MediaStagingError as exc:
        return with_library_upload_operation(
            media_staging_error_response(exc), operation_id
        )
    except LibraryLogicalQuotaExceededError as exc:
        return with_library_upload_operation(
            build_rest_error_response(
                error_code=exc.error_code,
                message="The Library logical media quota was exceeded.",
                status_code=422,
                extra={"limit_bytes": exc.limit_bytes},
            ),
            operation_id,
        )
    except LibraryUploadPolicyChangedError as exc:
        return with_library_upload_operation(
            build_rest_error_response(
                error_code=exc.error_code,
                message=str(exc),
                status_code=409,
            ),
            operation_id,
        )
    except ReadServiceError as exc:
        return with_library_upload_operation(
            read_service_error_response(exc), operation_id
        )
    except OperationalError as exc:
        if not is_transient_library_database_error(exc):
            raise
        return library_storage_temporarily_unavailable_response(
            request=request,
            operation_id=operation_id,
            stage=upload_stage,
        )
    except OSError:
        return library_storage_temporarily_unavailable_response(
            request=request,
            operation_id=operation_id,
            stage=upload_stage,
        )


def with_library_upload_operation(response: Response, operation_id: UUID) -> Response:
    response.headers[LIBRARY_UPLOAD_OPERATION_HEADER] = str(operation_id)
    return response


def library_storage_temporarily_unavailable_response(
    *,
    request: Request,
    operation_id: UUID,
    stage: str,
) -> Response:
    request_id = getattr(request.state, "request_id", None)
    try:
        rest_request_id = UUID(str(request_id)) if request_id is not None else None
    except ValueError:
        rest_request_id = None
    logger.warning(
        json.dumps(
            {
                "request_id": str(request_id) if request_id is not None else None,
                "stage": stage,
                "error_code": "library_storage_temporarily_unavailable",
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    response = build_rest_error_response(
        error_code="library_storage_temporarily_unavailable",
        message="Library source storage is temporarily unavailable; retry later.",
        status_code=503,
        request_id=rest_request_id,
    )
    response.headers["Retry-After"] = str(LIBRARY_STORAGE_RETRY_AFTER_SECONDS)
    return with_library_upload_operation(response, operation_id)


def is_transient_library_database_error(exc: OperationalError) -> bool:
    """Recognize SQLite storage/busy failures without masking schema defects."""

    original = exc.orig
    if not isinstance(original, sqlite3.OperationalError):
        return False
    error_code = getattr(original, "sqlite_errorcode", None)
    if isinstance(error_code, int):
        primary_code = error_code & 0xFF
        if primary_code in {
            sqlite3.SQLITE_BUSY,
            sqlite3.SQLITE_LOCKED,
            sqlite3.SQLITE_IOERR,
            sqlite3.SQLITE_FULL,
            sqlite3.SQLITE_READONLY,
            sqlite3.SQLITE_CANTOPEN,
        }:
            return True
    message = str(original).lower()
    return any(
        marker in message
        for marker in (
            "database is locked",
            "database table is locked",
            "disk i/o error",
            "database or disk is full",
            "unable to open database file",
            "attempt to write a readonly database",
        )
    )


def clean_upload_filename(filename: str | None) -> str:
    cleaned = (filename or "upload.txt").strip().replace("\\", "/")
    cleaned = cleaned.rsplit("/", 1)[-1].strip()
    return cleaned or "upload.txt"


def library_upload_suffix(filename: str) -> str:
    """Return the lowercase extension, or "" when there is none.

    Extensionless and dot-prefixed names (e.g. ".env") yield "" so they are
    rejected by the upload allow-list instead of silently passing as ".txt".
    """
    stem, separator, suffix = filename.rpartition(".")
    if not separator or not stem:
        return ""
    return f".{suffix.lower()}"
