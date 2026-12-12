"""Build the MCP tool input and output schemas from their runtime models."""

from backend.schemas.mcp.agent_tools import (
    BuildAgentInputBundleInput,
    BuildAgentInputBundleToolOutput,
    WriteAgentPageDraftInput,
    WriteAgentPageDraftToolOutput,
)
from backend.schemas.mcp.context_tools import (
    BeginContextEditInput,
    BeginContextEditToolOutput,
    BringInContextVersionInput,
    BringInContextVersionToolOutput,
    CiteInput,
    CiteToolOutput,
    CreateContextPageInput,
    CreateContextPageToolOutput,
    DiscardContextEditInput,
    DiscardContextEditToolOutput,
    ListMyContextEditsInput,
    ListMyContextEditsToolOutput,
    PatchContextEditInput,
    PatchContextEditToolOutput,
    PreviewContextMergeInput,
    PreviewContextMergeToolOutput,
    PublishContextEditInput,
    PublishContextEditToolOutput,
    SubmitContextEditForReviewInput,
    SubmitContextEditForReviewToolOutput,
    SubmitFeedbackInput,
    SubmitFeedbackToolOutput,
    UpdateContextEditInput,
    UpdateContextEditToolOutput,
)
from backend.schemas.mcp.maintenance_tools import (
    WikiMaintenanceInput,
    WikiMaintenanceOutput,
)
from backend.schemas.mcp.operation_tools import (
    GetOperationStatusInput,
    GetOperationStatusOutput,
)
from backend.schemas.mcp.read_tools import (
    FetchInput,
    FetchOutput,
    GetIndexInput,
    GetIndexOutput,
    GrepWikiInput,
    GrepWikiOutput,
    GuideInput,
    GuideOutput,
    ListAgentCategoriesInput,
    ListAgentCategoriesOutput,
    ListChangesInput,
    ListChangesOutput,
    ListContextDraftsInput,
    ListContextDraftsOutput,
    ListMyWorkspacesInput,
    ListMyWorkspacesOutput,
    ReadAgentPageInput,
    ReadAgentPageOutput,
    ReadConceptInput,
    ReadConceptOutput,
    ReadContextOutlineInput,
    ReadContextOutlineOutput,
    ReadInput,
    ReadOutput,
    ReadStructureMapInput,
    ReadStructureMapOutput,
    SearchInput,
    SearchOutput,
    WhatChangedInput,
    WhatChangedOutput,
)
from backend.schemas.mcp.review_tools import (
    ListRequestedChangesInput,
    ListRequestedChangesOutput,
)
from backend.schemas.mcp.upload_tools import UploadImageInput, UploadImageToolOutput


def build_mcp_schemas() -> dict[str, dict]:
    return {
        "preview_context_merge": {
            "input": PreviewContextMergeInput.model_json_schema(),
            "output": PreviewContextMergeToolOutput.model_json_schema(),
        },
        "bring_in_context_version": {
            "input": BringInContextVersionInput.model_json_schema(),
            "output": BringInContextVersionToolOutput.model_json_schema(),
        },
        "publish_context_edit": {
            "input": PublishContextEditInput.model_json_schema(),
            "output": PublishContextEditToolOutput.model_json_schema(),
        },
        "list_my_workspaces": {
            "input": ListMyWorkspacesInput.model_json_schema(),
            "output": ListMyWorkspacesOutput.model_json_schema(),
        },
        "get_operation_status": {
            "input": GetOperationStatusInput.model_json_schema(),
            "output": GetOperationStatusOutput.model_json_schema(),
        },
        "guide": {
            "input": GuideInput.model_json_schema(),
            "output": GuideOutput.model_json_schema(),
        },
        "search": {
            "input": SearchInput.model_json_schema(),
            "output": SearchOutput.model_json_schema(),
        },
        "fetch": {
            "input": FetchInput.model_json_schema(),
            "output": FetchOutput.model_json_schema(),
        },
        "grep_wiki": {
            "input": GrepWikiInput.model_json_schema(),
            "output": GrepWikiOutput.model_json_schema(),
        },
        "what_changed": {
            "input": WhatChangedInput.model_json_schema(),
            "output": WhatChangedOutput.model_json_schema(),
        },
        "read": {
            "input": ReadInput.model_json_schema(),
            "output": ReadOutput.model_json_schema(),
        },
        "get_index": {
            "input": GetIndexInput.model_json_schema(),
            "output": GetIndexOutput.model_json_schema(),
        },
        "read_concept": {
            "input": ReadConceptInput.model_json_schema(),
            "output": ReadConceptOutput.model_json_schema(),
        },
        "list_context_drafts": {
            "input": ListContextDraftsInput.model_json_schema(),
            "output": ListContextDraftsOutput.model_json_schema(),
        },
        "list_changes": {
            "input": ListChangesInput.model_json_schema(),
            "output": ListChangesOutput.model_json_schema(),
        },
        "list_agent_categories": {
            "input": ListAgentCategoriesInput.model_json_schema(),
            "output": ListAgentCategoriesOutput.model_json_schema(),
        },
        "read_agent_page": {
            "input": ReadAgentPageInput.model_json_schema(),
            "output": ReadAgentPageOutput.model_json_schema(),
        },
        "read_context_outline": {
            "input": ReadContextOutlineInput.model_json_schema(),
            "output": ReadContextOutlineOutput.model_json_schema(),
        },
        "read_structure_map": {
            "input": ReadStructureMapInput.model_json_schema(),
            "output": ReadStructureMapOutput.model_json_schema(),
        },
        "upload_image": {
            "input": UploadImageInput.model_json_schema(),
            "output": UploadImageToolOutput.model_json_schema(),
        },
        "cite": {
            "input": CiteInput.model_json_schema(),
            "output": CiteToolOutput.model_json_schema(),
        },
        "submit_feedback": {
            "input": SubmitFeedbackInput.model_json_schema(),
            "output": SubmitFeedbackToolOutput.model_json_schema(),
        },
        "write_agent_page_draft": {
            "input": WriteAgentPageDraftInput.model_json_schema(),
            "output": WriteAgentPageDraftToolOutput.model_json_schema(),
        },
        "build_agent_input_bundle": {
            "input": BuildAgentInputBundleInput.model_json_schema(),
            "output": BuildAgentInputBundleToolOutput.model_json_schema(),
        },
        "list_requested_changes": {
            "input": ListRequestedChangesInput.model_json_schema(),
            "output": ListRequestedChangesOutput.model_json_schema(),
        },
        "wiki_maintenance": {
            "input": WikiMaintenanceInput.model_json_schema(),
            "output": WikiMaintenanceOutput.model_json_schema(),
        },
        "create_context_page": {
            "input": CreateContextPageInput.model_json_schema(),
            "output": CreateContextPageToolOutput.model_json_schema(),
        },
        "begin_context_edit": {
            "input": BeginContextEditInput.model_json_schema(),
            "output": BeginContextEditToolOutput.model_json_schema(),
        },
        "update_context_edit": {
            "input": UpdateContextEditInput.model_json_schema(),
            "output": UpdateContextEditToolOutput.model_json_schema(),
        },
        "submit_context_edit_for_review": {
            "input": SubmitContextEditForReviewInput.model_json_schema(),
            "output": SubmitContextEditForReviewToolOutput.model_json_schema(),
        },
        "discard_context_edit": {
            "input": DiscardContextEditInput.model_json_schema(),
            "output": DiscardContextEditToolOutput.model_json_schema(),
        },
        "patch_context_edit": {
            "input": PatchContextEditInput.model_json_schema(),
            "output": PatchContextEditToolOutput.model_json_schema(),
        },
        "list_my_context_edits": {
            "input": ListMyContextEditsInput.model_json_schema(),
            "output": ListMyContextEditsToolOutput.model_json_schema(),
        },
    }
