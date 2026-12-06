import { inputTextError, markdownInputError, textInputLimit } from "../../shared/lib/inputPolicy";
import { autocompletion, closeBrackets, closeBracketsKeymap } from "@codemirror/autocomplete";
import {
  indentWithTab,
  redo,
  undo,
} from "@codemirror/commands";
import {
  bracketMatching,
  defaultHighlightStyle,
  foldGutter,
  foldKeymap,
  indentOnInput,
  syntaxHighlighting,
} from "@codemirror/language";
import { highlightSelectionMatches, searchKeymap } from "@codemirror/search";
import { Prec } from "@codemirror/state";
import type { EditorView as EditorViewType } from "@codemirror/view";
import {
  autoUpdate,
  computePosition,
  flip,
  offset,
  shift,
  type VirtualElement,
} from "@floating-ui/dom";
import {
  drawSelection,
  EditorView,
  highlightActiveLine,
  highlightActiveLineGutter,
  keymap,
  lineNumbers,
} from "@codemirror/view";
import {
  AlertCircle,
  AlertTriangle,
  AtSign,
  BookOpen,
  Bold,
  Brackets,
  CheckCircle2,
  CircleDashed,
  Code,
  Globe,
  Images,
  Italic,
  Keyboard,
  Link2,
  Loader2,
  Maximize2,
  MessageSquarePlus,
  Minimize2,
  MoreHorizontal,
  Pencil,
  Save,
  Send,
  Settings2,
  Share2,
  Strikethrough,
  Wand2,
  X,
} from "lucide-react";
import {
  type ChangeEvent as ReactChangeEvent,
  type CSSProperties,
  type FormEvent as ReactFormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  type RefObject,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  Link,
  useBlocker,
  useNavigate,
  useSearchParams,
} from "react-router-dom";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";

import { ApiError, apiErrorMessage } from "../../shared/api/client";
import { useAuth } from "../../shared/auth/AuthContext";
import {
  formatMarkdown as normalizeMarkdownApi,
} from "../../shared/api/operations";
import {
  autosavePage,
  bringInPageVersion,
  createPage,
  createPageComment,
  listPageTags,
  listPages,
  newIdempotencyKey,
  PageEditingUnavailableError,
  contextMergeConflictOf,
  ContextMergePreviewChanged,
  draftBaseSnapshotOf,
  executePreparedPagePublication,
  previewPageMerge,
  publishPageVersion,
  readEditablePage,
  readPage,
  sendPageAutosave,
  submitPageForReview,
} from "../../shared/api/pages";
import type { ContextMergeConflict, ContextMergePreview, DraftBaseSnapshot, EditableEntry, PagePayload, PageSummary, PreparedMergeChoice, PreparedPagePublication, PageWriteOptions, PublishPageVersionInput } from "../../shared/api/pages";
import { listLibraryItems } from "../../shared/api/library";
import type { LibraryItemSummary } from "../../shared/api/library";
import {
  type ContextMediaCapabilities,
  type ContextMediaAssetUrlResolver,
  contextMediaCapabilitiesAreCurrent,
  contextMediaUploadPolicy,
  contextMediaPageVersionContentUrl,
  getContextMediaCapabilities,
  PENDING_CONTEXT_MEDIA_CAPABILITIES,
} from "../../shared/api/contextMedia";
import { uploadImage as uploadEditorImage } from "../../shared/api/uploads";
import {
  listTree,
  listWorkspaces,
} from "../../shared/api/workspace";
import type { TreeNodePayload } from "../../shared/api/workspace";
import { AdvancedSection } from "../../shared/components/AdvancedSection";
import { Breadcrumbs, type BreadcrumbItem } from "../../shared/components/Breadcrumbs";
import { ChipInput } from "../../shared/components/ChipInput";
import { Dialog } from "../../shared/components/Dialog";
import { readReviewDraft, reviewDraftKey, writeReviewDraft } from "../../shared/lib/reviewDraftStorage";
import { EmojiPicker } from "../../shared/components/EmojiPicker";
import { FormField, joinIds } from "../../shared/components/FormField";
import { KeyboardShortcutsModal } from "../../shared/components/KeyboardShortcutsModal";
import { MobileDrawer } from "../../shared/components/MobileDrawer";
import { PanelVisibilityIcon } from "../../shared/components/PanelVisibilityIcon";
import { useWorkspaceRailState } from "../../shared/components/useWorkspaceRailState";
import { StatusBanner } from "../../shared/components/StatusBanner";
import { TreePickerDropdown } from "../../shared/components/TreePickerDropdown";
import { TreeRail } from "../../shared/components/TreeRail";
import { targetBreadcrumbs } from "../../shared/components/treeBreadcrumbs";
import { useMobileModalFocus } from "../../shared/components/useMobileModalFocus";
import { isAbortError } from "../../shared/lib/abortError";
import { isSafeBrowserQuery, matchBrowserRoute } from "../../shared/lib/browserRoutes";
import { BROWSER_ROUTES } from "../../shared/lib/browserRoutes.gen";
import type { ContextPublishNotice } from "../../shared/lib/contextPublishNavigation";
import {
  contextEditHref,
  contextPageHref,
  useRouteWorkspaceId,
  useWorkspaceRoute,
  workspacePath,
} from "../../shared/lib/workspaceRoutes";
import { formatVersionTimestamp } from "../../shared/lib/datetime";
import { isContextId } from "../../shared/lib/contextLinks";
import {
  formatUploadByteLimit,
  uploadAcceptValue,
  uploadFileRejection,
} from "../../shared/media/formatCapabilities";
import { normalizeSlugInput, slugify } from "../../shared/text/slug";
import { ContextMediaManagerDialog } from "./ContextMediaManagerDialog";
import { mergeOverlapCount, resolvedMergeResult } from "./contextMerge";
import { ContextMergeReferenceLimitError, formatContextMergeReferenceLimit, mergeErrorMessage } from "./contextMergeReferenceLimit";
import { useContextMerge } from "./useContextMerge";
import { EditorActionBar } from "./EditorActionBar";
import {
  MARKDOWN_GEOMETRY_CHANGE_EVENT,
  MarkdownView,
} from "./MarkdownView";
import { MarkdownSourceEditor } from "./MarkdownEditorKernel";
import {
  buildAnchorTable,
  lineToOffset,
  offsetToLine,
  scrollTopForAnchor,
  type ScrollAnchor,
  type ScrollAnchorSpan,
  viewportAnchor,
} from "./editorScrollMapping";
import {
  BLOCK_MENU_GROUP_LABELS,
  BLOCK_MENU_GROUPS,
  blockInsertPrefix,
  blockInsertRangeForSelection,
  blockSnippet,
  filterBlockEntries,
} from "./editorBlocks";
import type { BlockMenuEntry } from "./editorBlocks";
import { createEditorCompletionSource } from "./editorCompletions";
import {
  EDITOR_COMMANDS,
  editorCommandById,
  editorShortcutCodeMirrorKey,
  getMarkdownCommandState,
  isTextMutationCommand,
  planEditorCommand,
  type EditorCommand,
  type EditorCommandId,
  type EditorCommandState,
  type EditorMode,
} from "./editorCommands";
import {
  appendClosingCodeFence,
  findUnclosedCodeFence,
} from "./codeFenceBalance";
import { PagePublicShareControl } from "./PagePublicShareControl";
import { useLinkTargetPreview } from "./useLinkTargetPreview";
import { EditorCompactBar, EditorOverflowPanel, type EditorOverflowEntry } from "./EditorCompactChrome";
import { ReferencePicker, ReferencesControl, referencesNeedAttention, type ReferenceAction, type ReferenceChoice } from "./ReferenceEditor";
import { inlineCitationOccurrences, previewReferences, referenceHref, referenceKey, referenceTarget, selectedDocumentLink, unresolvedCitations } from "./documentReferences";
import { changePageReferences, type ReferenceRemoval, type ReferenceView } from "../../shared/api/references";
import {
  cancelAllImageUploads,
  canRetryImageUpload,
  cancelImageUpload as cancelQueuedImageUpload,
  createUploadTargetSnapshot as buildUploadTargetSnapshot,
  createEditorPasteHandlers,
  invalidateAllImageUploads,
  insertImageFilesAtRange,
  removeImageUpload,
  type EditorPasteOptions,
  type ImageUploadLifecycleStatus,
  type ImageUploadPlaceholder,
  type UploadTargetSnapshot,
  retryImageUpload,
} from "./editorPaste";
import {
  type MediaUploadCoordinatorState,
  type MediaUploadRejectionCode,
  summarizeMediaUploadBatches,
} from "./mediaUploadCoordinator";
import { clearEditorUploadSlots, countEditorUploadSlots } from "./editorUploadSlots";
import { RelatedLinkSuggestion } from "./RelatedLinkSuggestion";
import {
  DEFAULT_PAGE_METADATA,
  PAGE_TYPE_OPTIONS,
  type PageIcon,
  type PageMetadata,
  type PageType,
  normalizeAliases,
  normalizeTags,
  parsePageDocument,
  serializePageDocument,
} from "./pageFrontmatter";

type PageEditorProps = {
  mode: "create" | "edit";
  autosaveCheckpointMs?: number;
};

type SaveState =
  | "clean"
  | "dirty"
  | "saving"
  | "saving_with_newer_edits"
  | "error"
  | "conflict";
type PublicationState = "published" | "staged" | "never-published";
type StalePublishState = "idle" | "blocked" | "reloading" | "error";
type EditorConflict =
  // A save that overlapped another save of the same draft.
  | { kind: "merge" }
  // The draft this session saved to was discarded or rejected meanwhile.
  // `revision`/`contentHash`: the closed draft as it ended, which "Keep
  // changes" starts from; the editor's text keeps the base it was typed on.
  | { kind: "closed"; reason: "discarded" | "rejected" | null; versionId: string;
      revision?: number; contentHash?: string }
  // A finished version this editor started from (History, or "Keep changes")
  // now has a shared draft in its slot that lacks it: merge it in first.
  | { kind: "slot"; draftVersionId: string; commitVersionId: string }
  | { kind: "other" };
type ExecuteEditorCommandOptions = {
  replaceRange?: { from: number; to: number } | null;
};
type SaveOptions = {
  bodyOverride?: string;
  /** The whole draft to write instead of the editor's (a merge resolution). */
  draft?: DraftSnapshot;
  /** Part of combining an overlapping save: runs while the conflict shows. */
  resolveConflict?: boolean;
  publish?: boolean;
  publishDespiteFindings?: boolean;
  skipFenceCheck?: boolean;
  source?: "auto" | "manual";
};
type PageLoadState = "loading" | "ready" | "not_found" | "read_only" | "error";
type MediaUploadCapabilityState = "loading" | "ready" | "error";
type DraftSnapshot = {
  title: string;
  slug: string;
  body: string;
  destinationNodeId: string;
  icon: PageIcon;
  pageType: PageType;
  tags: string[];
  aliases: string[];
};
type InlineToolbarState = {
  visible: boolean;
  left: number;
  top: number;
};
type ActiveCommandState = Partial<Record<EditorCommandId, EditorCommandState>>;
type FloatingPosition = {
  left: number;
  top: number;
};
type EmojiPickerState = {
  insertPrefix: string;
  left: number;
  range: { from: number; to: number };
  top: number;
};
type LinkDialogState = {
  from: number;
  to: number;
  text: string;
  url: string;
  left: number;
  top: number;
};
type CommentPreviewState = {
  from: number;
  to: number;
  selectedText: string;
  note: string;
  left: number;
  top: number;
};
type AiInlineState = {
  from: number;
  to: number;
  left: number;
  top: number;
  selectedText: string;
};
type CloseAiInlineOptions = {
  restoreFocus?: boolean;
};
type FencePublishPrompt = {
  closingFence: string;
  message: string;
};

type ContextImageUploadEntry = ImageUploadPlaceholder & {
  status: ImageUploadLifecycleStatus;
  message?: string;
};

const PAGE_EDITOR_LOCAL_ERROR = {
  pageCreationNotStarted: "page_editor_page_creation_not_started",
  workspaceUnavailable: "page_editor_workspace_unavailable",
} as const;

const INLINE_TOOLBAR_MARGIN = 8;
const INLINE_TOOLBAR_ESTIMATED_WIDTH = 260;
const INLINE_TOOLBAR_ESTIMATED_HEIGHT = 44;
const LINK_POPOVER_ESTIMATED_WIDTH = 360;
// Includes the mobile 44px close/action targets. A stale 210px estimate placed
// the 249px form below the viewport and made its actions unreachable.
const LINK_POPOVER_ESTIMATED_HEIGHT = 360;
const COMMENT_POPOVER_ESTIMATED_WIDTH = 360;
const COMMENT_POPOVER_ESTIMATED_HEIGHT = 360;
const EDITOR_MODES: EditorMode[] = ["source", "reading", "split"];
const CONTEXT_RAIL_DRAWER_MAX_WIDTH = 1024;
const COMPACT_ACTION_BAR_MAX_WIDTH = 720;
const SINGLE_PANE_EDITOR_MAX_WIDTH = 640;
// The phone and tablet editor. A mouse-driven desktop at 1025px or wider keeps
// the full layout; touch tablets up to 1366px wide get this one as well.
const COMPACT_EDITOR_MAX_WIDTH = 1024;
const COMPACT_EDITOR_MAX_HEIGHT = 480;
const COMPACT_EDITOR_TOUCH_MAX_WIDTH = 1366;
const COARSE_POINTER_QUERY = "(pointer: coarse)";
const COMPACT_TITLE_IN_BAR_MIN_WIDTH = 900;
// Landscape only: portrait phones must not move the title (and lose its focus)
// when a browser shrinks the layout viewport for the keyboard.
const COMPACT_TITLE_IN_BAR_SHORT_MIN_WIDTH = 640;
// Larger than any browser-chrome collapse, smaller than any keyboard.
const COMPACT_KEYBOARD_MIN_HEIGHT = 120;
const TITLE_TEXTAREA_MIN_HEIGHT = 44;
const TITLE_TEXTAREA_MAX_HEIGHT = 132;
const TITLE_MAX_LENGTH = 256;
// Defense-in-depth for legacy or manually pasted upload markers. Interactive
// uploads keep their transient slots outside EditorState.doc.
const UPLOAD_PLACEHOLDER_PATTERN = /!\[[^\]]*\]\(\u200b/;

export const AUTOSAVE_CHECKPOINT_MS = 60_000;
const SAVED_JUST_NOW_MS = 60_000;

function sourceLineBoundaryOffset(
  view: EditorViewType,
  sourceElement: HTMLElement,
  boundaryLine: number,
) {
  const lineCount = view.state.doc.lines;
  if (boundaryLine <= 1) {
    return 0;
  }
  if (boundaryLine >= lineCount + 1) {
    return sourceElement.scrollHeight;
  }
  const line = view.state.doc.line(Math.floor(boundaryLine));
  const block = view.lineBlockAt(line.from);
  const scaleY = Number.isFinite(view.scaleY) && view.scaleY > 0 ? view.scaleY : 1;
  return Math.max(
    0,
    Math.min(
      sourceElement.scrollHeight,
      (view.documentPadding.top + block.top) / scaleY,
    ),
  );
}

function sourceOffsetToLine(
  view: EditorViewType,
  sourceElement: HTMLElement,
  contentOffset: number,
) {
  const lineCount = view.state.doc.lines;
  const safeOffset = Math.max(
    0,
    Math.min(sourceElement.scrollHeight, contentOffset),
  );
  if (safeOffset <= 0) {
    return 1;
  }
  if (safeOffset >= sourceElement.scrollHeight) {
    return lineCount + 1;
  }
  const scaleY = Number.isFinite(view.scaleY) && view.scaleY > 0 ? view.scaleY : 1;
  const block = view.lineBlockAtHeight(
    safeOffset * scaleY - view.documentPadding.top,
  );
  const startLine = view.state.doc.lineAt(block.from).number;
  const endBoundaryLine = Math.min(
    lineCount + 1,
    Math.max(startLine, view.state.doc.lineAt(block.to).number) + 1,
  );
  const startOffset = sourceLineBoundaryOffset(view, sourceElement, startLine);
  const endOffset = sourceLineBoundaryOffset(
    view,
    sourceElement,
    endBoundaryLine,
  );
  if (endOffset <= startOffset) {
    return startLine;
  }
  const fraction = Math.max(
    0,
    Math.min(1, (safeOffset - startOffset) / (endOffset - startOffset)),
  );
  return Math.min(
    lineCount + 1,
    startLine + fraction * (endBoundaryLine - startLine),
  );
}

function sourceLineToOffset(
  view: EditorViewType,
  sourceElement: HTMLElement,
  sourceLine: number,
) {
  const lineCount = view.state.doc.lines;
  const safeLine = Math.max(1, Math.min(lineCount + 1, sourceLine));
  if (safeLine >= lineCount + 1) {
    return sourceElement.scrollHeight;
  }
  const lineNumber = Math.floor(safeLine);
  const block = view.lineBlockAt(view.state.doc.line(lineNumber).from);
  const startLine = view.state.doc.lineAt(block.from).number;
  const endBoundaryLine = Math.min(
    lineCount + 1,
    Math.max(startLine, view.state.doc.lineAt(block.to).number) + 1,
  );
  const lineSpan = Math.max(1, endBoundaryLine - startLine);
  const fraction = Math.max(0, Math.min(1, (safeLine - startLine) / lineSpan));
  const startOffset = sourceLineBoundaryOffset(view, sourceElement, startLine);
  const endOffset = sourceLineBoundaryOffset(
    view,
    sourceElement,
    endBoundaryLine,
  );
  return startOffset + fraction * (endOffset - startOffset);
}

export function RoutedPageEditor(props: PageEditorProps) {
  const route = useWorkspaceRoute();
  const pageId = route?.targetKind === "page" ? route.targetId ?? "" : "";
  const [params] = useSearchParams();
  const versionId = params.get("version_id") ?? "";
  const startFrom = params.get("start_from") ?? "";
  return <PageEditor key={`${route?.workspaceId ?? ""}:${props.mode}:${pageId}:${versionId}:${startFrom}`} {...props} />;
}

// The text a person sees of a draft: its body and the metadata the editor shows.
function sameShownText(a: DraftBaseSnapshot, b: DraftBaseSnapshot) {
  const shown = (metadata: DraftBaseSnapshot["page_metadata"]) => {
    const value = (metadata ?? {}) as Record<string, unknown>;
    return JSON.stringify([value.title ?? null, value.page_type ?? null, value.tags ?? [], value.aliases ?? []]);
  };
  return a.body_md === b.body_md && shown(a.page_metadata) === shown(b.page_metadata);
}

export function PageEditor({
  mode,
  autosaveCheckpointMs = AUTOSAVE_CHECKPOINT_MS,
}: PageEditorProps) {
  const { i18n, t } = useTranslation("pages");
  const { t: tContext } = useTranslation("context");
  const { user: authUser } = useAuth();
  const actorId = authUser?.user_id ?? null;
  const translationRef = useRef(t);
  useEffect(() => {
    translationRef.current = t;
  }, [t]);
  const discardChangesMessage = t("editor.discardChanges", {
    defaultValue:
      "Leave this editor? Your changes are saved as a draft but are not yet visible to readers.",
  });
  const discardUnsavedChangesMessage = t("editor.discardUnsavedChanges", {
    defaultValue:
      "Leave this editor? Some changes have not finished saving. If you leave now, they may not be saved.",
  });
  const discardPendingUploadsMessage = t("editor.discardPendingUploads", {
    defaultValue:
      "Leave this editor? Unresolved uploads and unsaved edits cannot be recovered and will be lost.",
  });
  const workspaceRoute = useWorkspaceRoute();
  const routeWorkspaceId = useRouteWorkspaceId();
  const pageId = workspaceRoute?.targetKind === "page" ? workspaceRoute.targetId ?? "" : "";
  const slug = pageId;
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [pages, setPages] = useState<PageSummary[]>([]);
  const [page, setPage] = useState<PagePayload | null>(null);
  const [editorMergePreview, setEditorMergePreview] = useState<{ key: string; value: ContextMergePreview } | null>(null);
  // The open review of the draft being edited, as a read or a review request
  // showed it. Write responses do not carry reviews: a save keeps it unless
  // the save withdrew it.
  const [editorReview, setEditorReview] = useState<{ versionId: string; reviewId: string } | null>(null);
  const editorOpenReviewIdRef = useRef<string | null>(null);
  const [editorMergeReload, setEditorMergeReload] = useState(0);
  const editorMergePreviewRef = useRef<ContextMergePreview | null>(null);
  const [sourceSuggestions, setSourceSuggestions] = useState<LibraryItemSummary[]>([]);
  const [referencePickerMode, setReferencePickerMode] = useState<"metadata" | "inline" | null>(null);
  const [referenceQuery, setReferenceQuery] = useState("");
  const [referenceBusy, setReferenceBusy] = useState(false);
  const [referenceRetryAvailable, setReferenceRetryAvailable] = useState(false);
  const [referencesOpen, setReferencesOpen] = useState(false);
  const [inlineReferenceCache, setInlineReferenceCache] = useState<{ scope: string; entries: ReferenceView[] }>({ scope: "", entries: [] });
  const [title, setTitle] = useState("");
  const [pageSlug, setPageSlug] = useState(mode === "create" ? "" : slug);
  const [body, setBody] = useState("");
  const [pageIcon, setPageIcon] = useState<PageIcon>(DEFAULT_PAGE_METADATA.icon);
  const [pageType, setPageType] = useState<PageType>(DEFAULT_PAGE_METADATA.type);
  const [tagInput, setTagInput] = useState<string[]>([]);
  const [aliasInput, setAliasInput] = useState<string[]>([]);
  // Aliases run with truncateItems={false}, so an over-long entry is rejected
  // rather than silently trimmed. Without this the rejection was invisible:
  // Enter simply did nothing. CustomFormatEditor and FormatAliasGroupList
  // already surface ChipInput's onItemTooLong this way.
  const [aliasItemError, setAliasItemError] = useState<string | null>(null);
  const [tagQuery, setTagQuery] = useState("");
  const [tagSuggestions, setTagSuggestions] = useState<string[]>([]);
  const [status, setStatus] = useState<string | null>(null);
  const [publicationState, setPublicationState] = useState<PublicationState>(
    mode === "create" ? "never-published" : "published",
  );
  const [fencePublishPrompt, setFencePublishPrompt] =
    useState<FencePublishPrompt | null>(null);
  const [saveError, setSaveError] = useState(false);
  const [editorRevision, setEditorRevision] = useState(0);
  const [acknowledgedRevision, setAcknowledgedRevision] = useState(0);
  const [inFlightRevision, setInFlightRevision] = useState<number | null>(null);
  const [titleValidationRequested, setTitleValidationRequested] = useState(false);
  const [saveRelativeNow, setSaveRelativeNow] = useState(() => Date.now());
  const [workspaceId, setWorkspaceId] = useState<string | null>(null);
  const [workspaceSlug, setWorkspaceSlug] = useState<string | null>(null);
  const [editorPreferenceKey, setEditorPreferenceKey] = useState<string | null>(
    null,
  );
  const [workspaceVisibility, setWorkspaceVisibility] = useState("private");
  const [workspaceRole, setWorkspaceRole] = useState<string | null>(null);
  const [contextMediaCapabilities, setContextMediaCapabilities] =
    useState<ContextMediaCapabilities>(PENDING_CONTEXT_MEDIA_CAPABILITIES);
  const [mediaUploadCapabilityState, setMediaUploadCapabilityState] =
    useState<MediaUploadCapabilityState>("loading");
  const [contextTree, setContextTree] = useState<TreeNodePayload[]>([]);
  const [destinationNodeId, setDestinationNodeId] = useState("");
  const [isEditorReady, setIsEditorReady] = useState(false);
  const [pageLoadState, setPageLoadState] = useState<PageLoadState>("loading");
  const [editorMode, setEditorMode] = useState<EditorMode>("source");
  const [splitPercent, setSplitPercent] = useState(50);
  const [linkedScrolling, setLinkedScrolling] = useState(true);
  const [singlePaneViewport, setSinglePaneViewport] = useState(
    isSinglePaneEditorViewport,
  );
  const [stackedSplitViewport, setStackedSplitViewport] = useState(
    isStackedSplitEditorViewport,
  );
  const [compactActionBarViewport, setCompactActionBarViewport] = useState(
    isCompactActionBarViewport,
  );
  const [contextRailDrawerViewport, setContextRailDrawerViewport] = useState(
    isContextRailDrawerViewport,
  );
  const [compactEditorViewport, setCompactEditorViewport] = useState(
    isCompactEditorViewport,
  );
  const [compactTitleInBarViewport, setCompactTitleInBarViewport] = useState(
    isCompactTitleInBarViewport,
  );
  const [compactKeyboardOpen, setCompactKeyboardOpen] = useState(false);
  const [compactReviewInMenu, setCompactReviewInMenu] = useState(false);
  const [overflowOpen, setOverflowOpen] = useState(false);
  const [overflowAnchorLeft, setOverflowAnchorLeft] = useState(0);
  // Pages that failed to load keep the normal app shell so its navigation stays
  // available; everything else on a phone or tablet is the compact editor.
  const compactChrome =
    compactEditorViewport &&
    pageLoadState !== "error" &&
    pageLoadState !== "read_only" &&
    !(mode === "edit" && pageLoadState === "not_found");
  const contextRailUsesDrawer = contextRailDrawerViewport || compactChrome;
  const [focusModeRequested, setFocusMode] = useState(false);
  const focusMode = focusModeRequested && !compactChrome;
  const [contextRailOpen, setContextRailOpen] = useState(false);
  const contextRail = useWorkspaceRailState("context");
  const [mediaContentUrls, setMediaContentUrls] = useState<Record<string, string>>({});
  const [imageUploadEntries, setImageUploadEntries] =
    useState<ContextImageUploadEntry[]>([]);
  const [imageUploadBatches, setImageUploadBatches] =
    useState<MediaUploadCoordinatorState[]>([]);
  const imageUploadValidationMessagesRef = useRef(new WeakMap<File, string>());
  const [propertiesOpen, setPropertiesOpen] = useState(false);
  const [showAdvancedProperties, setShowAdvancedProperties] = useState(false);
  const [contextExpandedNodeIds, setContextExpandedNodeIds] = useState<string[]>([]);
  const [shortcutHelpOpen, setShortcutHelpOpen] = useState(false);
  const [mediaManagerOpen, setMediaManagerOpen] = useState(false);
  const [inlineToolbar, setInlineToolbar] = useState<InlineToolbarState>({
    visible: false,
    left: 0,
    top: 0,
  });
  const [activeCommandStates, setActiveCommandStates] =
    useState<ActiveCommandState>({});
  const [linkDialog, setLinkDialog] = useState<LinkDialogState | null>(null);
  const [commentPreview, setCommentPreview] = useState<CommentPreviewState | null>(null);
  const [commentSubmitting, setCommentSubmitting] = useState(false);
  const [aiInline, setAiInline] = useState<AiInlineState | null>(null);
  const [blockMenuTrigger, setBlockMenuTrigger] = useState<"manual" | "slash" | null>(null);
  const [blockMenuQuery, setBlockMenuQuery] = useState("");
  const [blockMenuPosition, setBlockMenuPosition] = useState<FloatingPosition | null>(null);
  const [propertiesPopoverPosition, setPropertiesPopoverPosition] =
    useState<FloatingPosition | null>(null);
  const [emojiPicker, setEmojiPicker] = useState<EmojiPickerState | null>(null);
  const [highlightedBlockIndex, setHighlightedBlockIndex] = useState(0);
  const [conflict, setConflict] = useState<EditorConflict | null>(null);
  const merge = useContextMerge();
  const [stalePublishState, setStalePublishState] =
    useState<StalePublishState>("idle");
  const [isSaving, setIsSaving] = useState(false);
  const savingRef = useRef(false);
  // A publish the author asked for while a save was in flight.
  const pendingPublishRef = useRef<SaveOptions | null>(null);
  // Multiple checkpoint/flush requests that arrive during one write collapse
  // into a single follow-up autosave after that write settles.
  const pendingAutosaveRef = useRef(false);
  const isComposingRef = useRef(false);
  const slugTouchedRef = useRef(mode === "edit");
  const titleRef = useRef<HTMLTextAreaElement | null>(null);
  const propertiesButtonRef = useRef<HTMLButtonElement | null>(null);
  const compactMoreButtonRef = useRef<HTMLButtonElement | null>(null);
  // The overflow button stands in for the Properties button in the compact
  // editor: the popover anchors to it and returns focus to it.
  const setCompactMoreButton = useCallback((element: HTMLButtonElement | null) => {
    compactMoreButtonRef.current = element;
    propertiesButtonRef.current = element;
  }, []);
  const closeOverflow = useCallback(() => setOverflowOpen(false), []);
  const propertiesPopoverRef = useRef<HTMLDivElement | null>(null);
  const propertiesDestinationMenuRef = useRef<HTMLDivElement | null>(null);
  const setPropertiesDestinationMenu = useCallback((element: HTMLDivElement | null) => {
    propertiesDestinationMenuRef.current = element;
  }, []);
  const editorViewRef = useRef<EditorViewType | null>(null);
  const referenceCommandOwnerRef = useRef<{ scope: string } | null>(null);
  const reviewSubmissionRef = useRef<{ scope: string; key: string } | null>(null);
  const pendingReferenceCommandRef = useRef<{
    scope: string; page: PagePayload; request: Parameters<typeof changePageReferences>[2];
    target: ReferenceRemoval; operation: "add" | "remove";
  } | null>(null);
  const referenceCommandScope = JSON.stringify([actorId, mode, slug, workspaceId]);
  const referenceCommandScopeRef = useRef(referenceCommandScope);
  referenceCommandScopeRef.current = referenceCommandScope;
  useLayoutEffect(() => {
    if (pendingReferenceCommandRef.current?.scope !== referenceCommandScope) {
      pendingReferenceCommandRef.current = null;
      setReferenceRetryAvailable(false);
    }
    const owner = referenceCommandOwnerRef.current;
    if (owner && owner.scope !== referenceCommandScope) {
      referenceCommandOwnerRef.current = null;
      savingRef.current = false;
      setIsSaving(false);
      setReferenceBusy(false);
    }
  }, [referenceCommandScope]);
  const referenceRangeRef = useRef<{ from: number; to: number } | null>(null);
  const referenceCacheScopeRef = useRef("");
  const referencePickerScopeRef = useRef("");
  const referenceSearchRef = useRef<(view: EditorViewType, from: number, to: number, query?: string) => void>(() => {});
  const previewPaneRef = useRef<HTMLDivElement | null>(null);
  const editorGridRef = useRef<HTMLDivElement | null>(null);
  const splitSeparatorRef = useRef<HTMLDivElement | null>(null);
  const splitPointerIdRef = useRef<number | null>(null);
  const syncPreviewToCaretRef = useRef<(view: EditorViewType) => void>(() => {});
  const frontmatterExtraLinesRef = useRef<string[]>([]);
  const pagesRef = useRef<PageSummary[]>([]);
  const sourceSuggestionsRef = useRef<LibraryItemSummary[]>([]);
  const pageIdRef = useRef<string | null>(null);
  const baseVersionIdRef = useRef<string | null>(null);
  const pageCreationPromiseRef = useRef<Promise<PagePayload> | null>(null);
  const destinationNodeIdRef = useRef(destinationNodeId);
  const contextMediaCapabilitiesRef = useRef<ContextMediaCapabilities>(
    PENDING_CONTEXT_MEDIA_CAPABILITIES,
  );
  const mediaUploadCapabilityCurrentRef = useRef(false);
  const workspaceIdRef = useRef<string | null>(null);
  const actorIdRef = useRef<string | null>(actorId);
  const actorSessionGenerationRef = useRef(1);
  const editorGenerationRef = useRef(1);
  const uploadAuthorityKeyRef = useRef<string | null>(null);
  // The latest render's save: work that resumes after an await (or from a
  // dialog) saves the editor's text as it is now, not as it was then.
  const saveRef = useRef<(options?: SaveOptions) => Promise<ContextMergeConflict | undefined>>(
    async () => undefined,
  );
  const autosaveBackstopRef = useRef<
    (options?: { allowInFlight?: boolean }) => boolean
  >(() => false);
  // One dismissal fires beforeunload *and* pagehide. The backstop never
  // updates lastSavedFingerprintRef, so it cannot dedupe itself; remember the
  // bytes it already shipped instead of latching a boolean, so a cancelled
  // dismissal followed by more edits still flushes.
  const dismissalAutosaveFingerprintRef = useRef<string | null>(null);
  const sessionVersionIdRef = useRef<string | null>(null);
  const editablePageRef = useRef<PagePayload | null>(null);
  const commandRef = useRef<(
    commandId: EditorCommandId,
    view?: EditorViewType | null,
    options?: ExecuteEditorCommandOptions,
  ) => boolean>(() => false);
  const openBlockMenuAtSelectionRef = useRef<
    (view?: EditorViewType | null) => void
  >(() => {});
  const syncInlineToolbarRef = useRef<(view: EditorViewType) => void>(() => {});
  const syncSlashBlockMenuRef = useRef<(view: EditorViewType) => void>(() => {});
  const blockMenuTriggerRef = useRef<"manual" | "slash" | null>(null);
  const blockMenuRangeRef = useRef<{ from: number; to: number } | null>(null);
  const blockMenuSearchRef = useRef<HTMLInputElement | null>(null);
  const blockMenuRef = useRef<HTMLDivElement | null>(null);
  const imageFileInputRef = useRef<HTMLInputElement | null>(null);
  const contextRailRef = useRef<HTMLDivElement | null>(null);
  const contextRailToggleRef = useRef<HTMLButtonElement | null>(null);
  const linkTextInputRef = useRef<HTMLInputElement | null>(null);
  const linkUrlInputRef = useRef<HTMLInputElement | null>(null);
  const linkPopoverRef = useRef<HTMLFormElement | null>(null);
  const commentNoteRef = useRef<HTMLTextAreaElement | null>(null);
  const pendingImageInsertRef = useRef<{
    insertPrefix: string;
    range: { from: number; to: number };
  } | null>(null);
  const navigationConfirmedRef = useRef(false);
  const isEditorMountedRef = useRef(true);
  const autoSaveTimerRef = useRef<number | null>(null);
  const saveRequestIdRef = useRef(0);
  const editorRevisionRef = useRef(0);
  const acknowledgedRevisionRef = useRef(0);
  const inFlightRevisionRef = useRef<number | null>(null);
  const reviewEditCompletedRef = useRef(false);
  const latestDraftRef = useRef<DraftSnapshot>(emptyDraft(mode, slug));
  const lastSavedRef = useRef<DraftSnapshot>(emptyDraft(mode, slug));
  const lastSavedFingerprintRef = useRef<string | null>(null);
  const [draftContainsChanges, setDraftContainsChanges] = useState(false);
  const draftBaseSnapshotRef = useRef<DraftBaseSnapshot | null>(null);
  // The references the editor last showed as they stand: on opening,
  // creating or reloading, from the person's own reference command, or when a held
  // Publish showed the draft. Others' references that a save or upload
  // brought in are not shown until then; the list may stay closed.
  const shownReferencesHashRef = useRef<string | null>(null);
  const preparedPublicationRef = useRef<{ key: string; command: PreparedPagePublication } | null>(null);
  const publicationKey = useCallback((workspace: string, page: string) => {
    return reviewDraftKey(actorIdRef.current ?? "", workspace, `context-page:${page}`) + ".publication";
  }, []);
  const pendingPublication = useCallback((key: string): PreparedPagePublication | undefined => {
    if (preparedPublicationRef.current?.key === key) return preparedPublicationRef.current.command;
    try {
      const value = JSON.parse(readReviewDraft(key) || "null") as PreparedPagePublication | null;
      return value && typeof value.versionId === "string" && typeof value.request?.idempotency_key === "string" &&
        typeof value.request.result_hash === "string" ? value : undefined;
    } catch { return undefined; }
  }, []);
  const clearPendingPublication = useCallback((key: string) => {
    writeReviewDraft(key, "");
    if (preparedPublicationRef.current?.key === key) preparedPublicationRef.current = null;
  }, []);
  // A prepared publication whose outcome is unknown (its response was lost)
  // ends the merge dialog and is replayed as it was, idempotency key and all,
  // by the next Publish, so one publication is never sent twice. A command the
  // server answered is settled and forgotten.
  async function publishEditorPage(workspace: string, id: string, versionId: string,
    intent: Pick<PublishPageVersionInput, "reason" | "publish_despite_findings" | "expected_content_hash" | "expected_references_hash" | "expected_review_item_id">,
    options: PageWriteOptions & {
      /** The merge shown beside Publish, when what is published is what was shown. */
      shownPreview?: ContextMergePreview | null;
    } = {}) {
    const key = publicationKey(workspace, id);
    const publish = async (mergeChoice?: PreparedMergeChoice) => {
      try {
        const result = await publishPageVersion(workspace, id, versionId, intent, {
          ...options,
          mergeChoice,
          preparedPublication: mergeChoice ? undefined : pendingPublication(key),
          onPublicationPrepared(command) {
            preparedPublicationRef.current = { key, command };
            writeReviewDraft(key, JSON.stringify(command));
          },
        });
        clearPendingPublication(key);
        return result;
      } catch (error) {
        if (error instanceof ApiError && error.status >= 400 && error.status < 500) clearPendingPublication(key);
        throw error;
      }
    };
    const shown = editorMergePreviewRef.current;
    const target = {
      // Publishing that names an open review approves it.
      kind: intent.expected_review_item_id ? "approve" as const : "publish" as const,
      workspaceId: workspace,
      pageId: id,
      publishedVersionNumber: page?.published_version_no ?? null,
      write: publish,
    };
    if (pendingPublication(key)) return publish();
    // Unchanged since it was shown: publish exactly that merge.
    if (options.shownPreview && options.shownPreview.version_id === versionId) {
      return merge.runMergeWrite({ ...target, preview: options.shownPreview });
    }
    // A save came first: its merge is new. Publishing the draft itself is
    // what the author sees; a merge with the published version is published
    // only if the bar showed the same kind of merge with the same version.
    return merge.runMergeWrite({
      ...target,
      loadPreview: async () => {
        const fresh = await previewPageMerge(workspace, id, versionId, { signal: options.signal });
        if (fresh.reference_limit) {
          setEditorMergePreview({ key: "refused", value: fresh });
          return fresh;
        }
        if (fresh.kind !== "fast_forward" && (!shown || shown.kind !== fresh.kind
          || (shown.published_version_id ?? null) !== (fresh.published_version_id ?? null))) {
          setEditorMergePreview({ key: "refused", value: fresh });
          throw new ContextMergePreviewChanged();
        }
        return fresh;
      },
    });
  }

  const propertiesPopoverId = useId();
  const propertiesPopoverTitleId = useId();
  const reloadDiscardWarningId = useId();
  const stalePublishReloadWarningId = useId();

  const normalizedSlug = slugify(pageSlug);
  const normalizedTags = useMemo(() => normalizeTags(tagInput), [tagInput]);
  const normalizedAliases = useMemo(
    () => normalizeAliases(aliasInput),
    [aliasInput],
  );
  const aliasValidationMessage = aliasInput.some((alias) => Boolean(inputTextError(alias, 80))) ||
    aliasInput.filter((alias) => alias.trim()).length > 32
    ? t("editor.aliasesError", { defaultValue: "Use up to 32 aliases, each 80 characters or fewer." })
    : null;
  const pageMetadata = useMemo<PageMetadata>(() => ({
    aliases: normalizedAliases,
    extraLines: frontmatterExtraLinesRef.current,
    icon: pageIcon,
    tags: normalizedTags,
    type: pageType,
  }), [normalizedAliases, normalizedTags, pageIcon, pageType]);
  const hasPendingImageUpload =
    imageUploadEntries.some((entry) => entry.status !== "succeeded") ||
    UPLOAD_PLACEHOLDER_PATTERN.test(body);
  const contextMediaInputAccept = uploadAcceptValue(
    contextMediaUploadPolicy(contextMediaCapabilities),
  );
  // A review link names one draft and its review. Unless the editor holds
  // that open draft, the review is not this one: the page is edited as
  // ordinary, and the link's review leaves the address.
  const reviewLinkVersionRef = useRef(searchParams.get("from") === "review" ? searchParams.get("version_id") : null);
  const [reviewLinkLeft, setReviewLinkLeft] = useState(false);
  // Read by a save already running when the link is left.
  const reviewLinkLeftRef = useRef(false);
  const leaveReviewLinkUnlessHeld = useCallback((held: { version_id: string; version_status?: string | null }) => {
    if (!reviewLinkVersionRef.current ||
        (held.version_id === reviewLinkVersionRef.current && held.version_status === "draft")) return;
    reviewLinkVersionRef.current = null;
    reviewLinkLeftRef.current = true;
    setReviewLinkLeft(true);
    const url = new URL(window.location.href);
    if (url.searchParams.get("from") === "review") url.searchParams.delete("from");
    url.searchParams.delete("reviewItemId");
    url.searchParams.delete("review_item_id");
    window.history.replaceState(window.history.state, "", url);
  }, []);
  const fromReview = !reviewLinkLeft && searchParams.get("from") === "review";
  const reviewItemId =
    mode === "edit" && !reviewLinkLeft
      ? searchParams.get("reviewItemId") ?? searchParams.get("review_item_id")
      : null;
  const createParentNodeId = mode === "create" ? searchParams.get("parent") : null;
  // Lint's "link these two pages" remedy: suggest a link to this page. Only a
  // page id is accepted; it becomes part of an API path.
  const suggestLinkParam = mode === "edit" ? searchParams.get("suggest_link") : null;
  const suggestLinkPageId =
    suggestLinkParam && isContextId(suggestLinkParam) ? suggestLinkParam : null;
  const createInitialTitle = mode === "create" ? normalizeInitialTitle(searchParams.get("title")) : "";
  const selectedEditVersionId = searchParams.get("version_id") ?? undefined;
  // History "Start from this version": the version a new draft starts from.
  const startFromVersionId = mode === "edit" ? searchParams.get("start_from") ?? undefined : undefined;
  const isLinkDialogOpen = Boolean(linkDialog);
  const isCommentPreviewOpen = Boolean(commentPreview);
  const isCurrentUploadTarget = useCallback((snapshot: UploadTargetSnapshot) => {
    return (
      snapshot.actorSessionGeneration === actorSessionGenerationRef.current &&
      snapshot.editorGeneration === editorGenerationRef.current &&
      snapshot.workspaceId === workspaceIdRef.current &&
      snapshot.pageId === pageIdRef.current
    );
  }, []);
  // Uploads stay valid while the person, workspace, document and the version
  // they chose to open stay the same. Saves, references and uploads that move
  // the editor to another draft of the same document do not end them.
  const routeVersionKey = JSON.stringify([selectedEditVersionId ?? null, startFromVersionId ?? null]);
  const routeVersionKeyRef = useRef(routeVersionKey);
  routeVersionKeyRef.current = routeVersionKey;
  const uploadAuthorityKeyOf = useCallback((actor: string | null | undefined, workspace: string | null | undefined,
    pageId: string | null | undefined) => JSON.stringify([actor ?? null, mode, slug, workspace ?? null, pageId ?? null,
    routeVersionKeyRef.current]), [mode, slug]);
  // The finished version the person chose to start from: History "Start
  // from this version", or "Keep changes" on a closed draft.
  const forkSourceRef = useRef(startFromVersionId);
  useLayoutEffect(() => {
    forkSourceRef.current = startFromVersionId;
  }, [startFromVersionId]);
  // Keep or Discard after a closed draft: one choice at a time.
  const resolvingClosedRef = useRef(false);
  const [resolvingClosed, setResolvingClosed] = useState(false);
  // The draft the editor writes to holds text the editor has not shown: its
  // content differs from the base the editor's text was typed on (another
  // person's save, a joined draft). Publishing waits until it is shown.
  const serverTextUnshown = () => {
    const shown = draftBaseSnapshotRef.current;
    const target = editablePageRef.current;
    return Boolean(shown && target && !sameShownText(shown, draftBaseSnapshotOf(target)));
  };
  // Saves from the finished version the person chose to start from name it,
  // so the server continues that version's slot: its shared draft, or a new
  // draft from the version when the slot has none.
  const startFromFor = useCallback((base: { version_id: string; version_status?: string | null }) => (
    isFinishedVersion(base) && base.version_id === forkSourceRef.current ? base.version_id : undefined
  ), []);
  // The slot conflict a save just met, read right after "Keep changes" saves.
  const startSlotTakenRef = useRef<{ draftVersionId: string; commitVersionId: string } | null>(null);
  const takeStartSlotConflict = () => {
    const taken = startSlotTakenRef.current;
    startSlotTakenRef.current = null;
    return taken;
  };
  // History start from a closed version whose slot has a shared draft.
  const [startOffer, setStartOffer] = useState<EditableEntry["startOffer"]>(null);
  // The merge of a History start into its slot's shared draft, read when the
  // question shows so the person sees the result before merging.
  const [startMergePreview, setStartMergePreview] = useState<
    { key: string; status: "loading" | "ready" | "error"; value?: ContextMergePreview } | null
  >(null);
  const [startMergeReload, setStartMergeReload] = useState(0);
  // Counts adopted server responses: a later response decides the target.
  const adoptionSeqRef = useRef(0);
  const adoptWrittenDraftRef = useRef<(pageId: string, versionId: string, isCurrent: () => boolean,
    adoptedBefore: number, dispatchedRevision?: number) => Promise<void>>(async () => undefined);
  // Adopt server concurrency metadata immediately, including before React renders.
  const adoptEditablePage = useCallback((updated: PagePayload) => {
    adoptionSeqRef.current += 1;
    setEditorReview((current) =>
      current && current.versionId === updated.version_id && !(updated.superseded_review_count ?? 0)
        ? current
        : null);
    editablePageRef.current = updated;
    // A new page's references are the editor's own when it is created.
    if (shownReferencesHashRef.current === null) shownReferencesHashRef.current = updated.references_hash ?? "";
    pageIdRef.current = updated.id;
    baseVersionIdRef.current = updated.version_id;
    sessionVersionIdRef.current = updated.version_id;
    draftBaseSnapshotRef.current = draftBaseSnapshotOf(updated);
    setPage(updated);
    if (mode === "edit") {
      const url = new URL(window.location.href);
      url.searchParams.set("version_id", updated.version_id);
      // The draft now exists: reopening the link edits it.
      if (updated.version_status === "draft") url.searchParams.delete("start_from");
      window.history.replaceState(window.history.state, "", url);
    }
    leaveReviewLinkUnlessHeld(updated);
  }, [leaveReviewLinkUnlessHeld, mode]);
  const closeContextRail = useCallback(() => setContextRailOpen(false), []);
  // One page per editor: a save, upload or reference command that finds no
  // page joins the creation in flight or starts it. The editor's own new page
  // is not an authority change for the uploads waiting on it.
  const createEditorPage = useCallback((
    workspace: string,
    request: Parameters<typeof createPage>[1],
    options: { signal?: AbortSignal; onCreated?: (created: PagePayload) => PagePayload } = {},
  ): { promise: Promise<PagePayload>; started: boolean } => {
    const inFlight = pageCreationPromiseRef.current;
    if (inFlight) return { promise: inFlight, started: false };
    const generation = editorGenerationRef.current;
    const creation = createPage(workspace, request, { signal: options.signal }).then((created) => {
      if (editorGenerationRef.current === generation && workspaceIdRef.current === workspace) {
        uploadAuthorityKeyRef.current = uploadAuthorityKeyOf(actorIdRef.current, workspace, created.id);
      }
      return options.onCreated ? options.onCreated(created) : created;
    });
    const tracked = creation.finally(() => {
      if (pageCreationPromiseRef.current === tracked) pageCreationPromiseRef.current = null;
    });
    pageCreationPromiseRef.current = tracked;
    return { promise: tracked, started: true };
  }, [uploadAuthorityKeyOf]);
  const imageUploadOptions = useMemo<EditorPasteOptions>(() => ({
    getWorkspaceId: () => workspaceIdRef.current,
    getUploadBatchCapabilities() {
      return contextMediaCapabilitiesRef.current;
    },
    isUploadCapabilityCurrent() {
      return mediaUploadCapabilityCurrentRef.current;
    },
    uploadCapabilitiesUnavailableMessage() {
      return translationRef.current("editor.imageUploadCapabilitiesUnavailable", {
        defaultValue: "Current media upload limits are unavailable. Try again after they load.",
      });
    },
    uploadInsertionInvalidatedMessage() {
      return translationRef.current("editor.imageUploadRetryMissing", {
        defaultValue: "The upload insertion slot was removed. Insert the image again.",
      });
    },
    async createUploadTargetSnapshot(file, operationId, signal) {
      const actorSessionGeneration = actorSessionGenerationRef.current;
      const editorGeneration = editorGenerationRef.current;
      const workspaceId = workspaceIdRef.current;
      const policyRevision = contextMediaCapabilitiesRef.current.policy_revision;
      if (!workspaceId) {
        throw new Error(PAGE_EDITOR_LOCAL_ERROR.workspaceUnavailable);
      }
      // The upload names the version the editor shows; the server attaches
      // the image to the draft the slot rules choose.
      let pageId = pageIdRef.current;
      let editingVersionId = baseVersionIdRef.current;
      if (!pageId || !editingVersionId) {
        // No page exists yet for this brand-new draft. Page-first creation
        // (createPage with no slug) gives a real page id and editing version
        // id at once, so the upload targets the normal /pages/{id}/media
        // route from its very first attempt.
        const { promise: creationPromise } = createEditorPage(workspaceId, {
          placement_parent_node_id: destinationNodeIdRef.current || null,
          body_md: "",
        }, {
          onCreated(created) {
            // Others may wait for this page too: a stale upload only skips
            // taking it here, and its own target check below ends it.
            if (
              actorSessionGenerationRef.current !== actorSessionGeneration ||
              editorGenerationRef.current !== editorGeneration ||
              workspaceIdRef.current !== workspaceId
            ) {
              return created;
            }
            pageIdRef.current = created.id;
            baseVersionIdRef.current = created.version_id;
            sessionVersionIdRef.current = created.version_id;
            // A page created only because an image was pasted before any
            // title/slug existed would otherwise leave the slug field
            // permanently empty: it freezes (disabled) the instant `page` is
            // set, and canSave requires a non-empty slug. Seed it from the
            // server placeholder unless the author already typed one.
            setPageSlug((current) => (current.trim() ? current : created.slug));
            adoptEditablePage(created);
            setPublicationState("never-published");
            return created;
          },
        });
        const created = await waitForPromiseOrAbort(creationPromise, signal);
        pageId = created.id;
        editingVersionId = created.version_id;
      }
      throwIfAborted(signal);
      if (!pageId || !editingVersionId) {
        throw new Error(PAGE_EDITOR_LOCAL_ERROR.pageCreationNotStarted);
      }
      const snapshot = buildUploadTargetSnapshot({
        actorSessionGeneration,
        editingVersionId,
        editorGeneration,
        file,
        operationId,
        pageId,
        policyRevision,
        startFromVersionId: editingVersionId === forkSourceRef.current ? editingVersionId : undefined,
        workspaceId,
      });
      if (!isCurrentUploadTarget(snapshot)) {
        throw new DOMException("Upload target is no longer current.", "AbortError");
      }
      return snapshot;
    },
    isUploadTargetCurrent: isCurrentUploadTarget,
    async refreshUploadPolicy() {
      const workspaceId = workspaceIdRef.current;
      const editorGeneration = editorGenerationRef.current;
      if (!workspaceId) {
        throw new Error(PAGE_EDITOR_LOCAL_ERROR.workspaceUnavailable);
      }
      mediaUploadCapabilityCurrentRef.current = false;
      setMediaUploadCapabilityState("loading");
      try {
        const refreshed = await getContextMediaCapabilities(workspaceId);
        if (workspaceIdRef.current !== workspaceId ||
            editorGenerationRef.current !== editorGeneration) {
          throw new DOMException("Upload target is no longer current.", "AbortError");
        }
        if (!contextMediaCapabilitiesAreCurrent(refreshed)) {
          throw new Error("Context media capabilities were unavailable or invalid.");
        }
        contextMediaCapabilitiesRef.current = refreshed;
        setContextMediaCapabilities(refreshed);
        mediaUploadCapabilityCurrentRef.current = true;
        setMediaUploadCapabilityState("ready");
        return refreshed;
      } catch (error) {
        mediaUploadCapabilityCurrentRef.current = false;
        setMediaUploadCapabilityState("error");
        if (!isEditorMountedRef.current) throw error;
        setStatus(translationRef.current("editor.imageUploadPolicyRefreshFailed", {
          defaultValue: "Media upload policy changed, but its current limits could not be loaded.",
        }));
        throw error;
      }
    },
    onUploadError(file, _message, rejectionCode) {
      if (!isEditorMountedRef.current) return;
      const validationMessage = imageUploadValidationMessagesRef.current.get(file);
      imageUploadValidationMessagesRef.current.delete(file);
      const rejectionMessage = rejectionCode
        ? imageUploadRejectionMessage(rejectionCode, translationRef.current)
        : null;
      const safeMessage = validationMessage ?? rejectionMessage ??
        (mediaUploadCapabilityCurrentRef.current
          ? translationRef.current("editor.imageUploadRequestFailed", {
              defaultValue: "Request failed. Please try again.",
            })
          : translationRef.current("editor.imageUploadCapabilitiesUnavailable", {
              defaultValue:
                "Current media upload limits are unavailable. Try again after they load.",
            }));
      setStatus(translationRef.current("editor.imageUploadFailed", {
        defaultValue: "Image upload failed for {{name}}: {{error}}",
        error: safeMessage,
        name: file.name || "image",
      }));
    },
    onUploadBatchesChange(batches) {
      if (!isEditorMountedRef.current) return;
      setImageUploadBatches([...batches]);
    },
    onUploadStateChange(upload, nextStatus, message) {
      if (!isEditorMountedRef.current) return;
      setImageUploadEntries((current) => {
        const nextEntry: ContextImageUploadEntry = {
          ...upload,
          status: nextStatus,
          message,
        };
        return current.some((entry) => entry.marker === upload.marker)
          ? current.map((entry) =>
              entry.marker === upload.marker ? nextEntry : entry,
            )
          : [...current, nextEntry];
      });
    },
    validateImageFile(file) {
      const rejection = uploadFileRejection(
        file,
        contextMediaUploadPolicy(contextMediaCapabilitiesRef.current),
      );
      if (!rejection) {
        imageUploadValidationMessagesRef.current.delete(file);
        return null;
      }
      if (rejection.reason === "too_large") {
        const message = translationRef.current("editor.imageUploadTooLarge", {
          maxSize: formatUploadByteLimit(rejection.maxBytes),
          defaultValue: "This image exceeds the {{maxSize}} upload limit.",
        });
        imageUploadValidationMessagesRef.current.set(file, message);
        return message;
      }
      const message = translationRef.current("editor.imageUploadUnsupported", {
        defaultValue:
          "Choose an image format allowed by the current workspace upload policy.",
      });
      imageUploadValidationMessagesRef.current.set(file, message);
      return message;
    },
    async uploadImage(file, context) {
      throwIfAborted(context.signal);
      if (!isCurrentUploadTarget(context.targetSnapshot)) {
        throw new DOMException("Upload target is no longer current.", "AbortError");
      }
      const adoptedBefore = adoptionSeqRef.current;
      const inputRevision = editorRevisionRef.current;
      const startFromVersionId = context.targetSnapshot.startFromVersionId;
      const result = await uploadEditorImage({
        file,
        marker: context.marker,
        editingVersionId: context.editingVersionId,
        // Captured with the marker: every retry of this upload sends the same request.
        startFromVersionId,
        workspaceId: context.targetSnapshot.workspaceId,
        pageId: context.pageId,
        policyRevision: context.targetSnapshot.policyRevision,
        signal: context.signal,
      }).catch((error: unknown) => {
        // Refused for where the image would go: the same question a save
        // asks, while the editor still writes there. Once the start is
        // merged in, retrying reaches that draft.
        if (error instanceof ApiError && error.status === 409 && isCurrentUploadTarget(context.targetSnapshot) &&
            baseVersionIdRef.current === context.editingVersionId) {
          const body = error.body;
          if (body.error_code === "context_start_has_shared_draft" && startFromVersionId) {
            setConflict({ kind: "slot", draftVersionId: body.server_version_id ?? "", commitVersionId: startFromVersionId });
          } else if (body.error_code === "context_draft_closed") {
            setConflict({ kind: "closed", reason: body.closed_reason ?? null,
              versionId: body.server_version_id || context.editingVersionId,
              revision: body.server_editing_revision, contentHash: body.server_content_hash });
          }
        }
        throw error;
      });
      throwIfAborted(context.signal);
      if (!isCurrentUploadTarget(context.targetSnapshot)) {
        throw new DOMException("Upload target is no longer current.", "AbortError");
      }
      // The image went to another draft than the one shown: follow it, unless
      // a later server response already chose where this editor writes.
      if (result.version_id && result.version_id !== baseVersionIdRef.current &&
          adoptionSeqRef.current === adoptedBefore) {
        const snapshot = context.targetSnapshot;
        await adoptWrittenDraftRef.current(result.page_id, result.version_id, () => isCurrentUploadTarget(snapshot),
          adoptedBefore, inputRevision).catch(() => undefined);
      }
      const assetId = result.asset_id;
      const contentUrl = result.content_url;
      if (assetId && contentUrl) {
        setMediaContentUrls((current) => ({
          ...current,
          [assetId]: contentUrl,
        }));
      }
      return result;
    },
  }), [adoptEditablePage, createEditorPage, isCurrentUploadTarget]);
  const bodyAriaLabel = t("editor.bodyAria", { defaultValue: "Markdown body" });
  const resolveContextMediaAsset = useMemo<ContextMediaAssetUrlResolver>(
    () => (assetId: string) => {
      const uploadContentUrl = mediaContentUrls[assetId];
      if (uploadContentUrl) {
        return { status: "ready", url: uploadContentUrl };
      }
      if (page?.id && page.version_id) {
        return {
          status: "ready",
          url: contextMediaPageVersionContentUrl(
            page.workspace_id,
            page.id,
            page.version_id,
            assetId,
          ),
        };
      }
      return { status: "unavailable", reason: "asset_url_unavailable" };
    },
    [mediaContentUrls, page?.id, page?.version_id, page?.workspace_id],
  );
  const referenceCacheScope = JSON.stringify([actorId, workspaceId, mode, slug, page?.id ?? null]);
  const [parsedCitations, setParsedCitations] = useState<{ scope: string; body: string; occurrences: ReturnType<typeof inlineCitationOccurrences> }>({ scope: "", body: "", occurrences: [] });
  useEffect(() => {
    if (!body.includes("@cite{")) return;
    const timer = window.setTimeout(() => {
      setParsedCitations({ scope: referenceCacheScope, body, occurrences: inlineCitationOccurrences(body) });
    }, 250);
    return () => window.clearTimeout(timer);
  }, [body, referenceCacheScope]);
  const citationBody = body.includes("@cite{") && parsedCitations.scope === referenceCacheScope ? parsedCitations.body : body;
  const inlineReferences = useMemo(() => body.includes("@cite{") && parsedCitations.scope === referenceCacheScope ? parsedCitations.occurrences : [], [body, parsedCitations, referenceCacheScope]);
  referenceCacheScopeRef.current = referenceCacheScope;
  const knownReferences = useMemo(() => {
    const stored = page?.references ?? [];
    const merged = new Map<string, ReferenceView>(stored.map((ref) => [referenceKey(ref), ref]));
    for (const cached of inlineReferenceCache.scope === referenceCacheScope ? inlineReferenceCache.entries : []) {
      const previous = merged.get(referenceKey(cached));
      merged.set(referenceKey(cached), { ...cached, metadata_present: previous?.metadata_present ?? cached.metadata_present, note: previous?.note ?? cached.note, metadata_id: previous?.metadata_id });
    }
    return [...merged.values()];
  }, [page?.references, inlineReferenceCache, referenceCacheScope]);
  const editorReferences = useMemo(
    () => workspaceId ? previewReferences(citationBody, knownReferences, workspaceId, page?.body_md, inlineReferences) : [],
    [citationBody, page?.body_md, knownReferences, inlineReferences, workspaceId],
  );
  const unresolvedInlineCitations = useMemo(
    () => workspaceId ? unresolvedCitations(knownReferences, workspaceId, inlineReferences) : [],
    [knownReferences, inlineReferences, workspaceId],
  );
  // A reference change that may have reached the server blocks saving until
  // it is retried or reconciled; the list holding those actions opens itself.
  useEffect(() => { if (referenceRetryAvailable) setReferencesOpen(true); }, [referenceRetryAvailable]);
  referenceSearchRef.current = (_view, from, to, query = "") => {
    referenceRangeRef.current = { from, to };
    setReferenceQuery(query);
    openReferencePicker("inline");
  };
  const extensions = useMemo(
    () => [
      lineNumbers(),
      highlightActiveLineGutter(),
      foldGutter(),
      drawSelection(),
      indentOnInput(),
      syntaxHighlighting(defaultHighlightStyle, { fallback: true }),
      bracketMatching(),
      closeBrackets(),
      highlightActiveLine(),
      highlightSelectionMatches(),
      autocompletion({
        override: [createEditorCompletionSource(pagesRef, sourceSuggestionsRef, workspaceIdRef, {
          label: t("references.choose"),
          open: (view, from, to, query) => referenceSearchRef.current(view, from, to, query),
        })],
      }),
      createEditorPasteHandlers(imageUploadOptions),
      // CodeMirror's parsed `Mod-/` key descriptor is not dispatched by
      // WebKit even though the native Ctrl+/ event reaches the editor. Handle
      // this one palette shortcut at the editor DOM boundary so every engine
      // follows the same single path and selection remains owned by the view.
      // Highest precedence is required because defaultKeymap also owns Mod-/
      // for toggleComment; letting that handler win would mutate Markdown.
      Prec.highest(
        EditorView.domEventHandlers({
          keydown(event, view) {
            if (
              !event.isComposing &&
              (event.metaKey || event.ctrlKey) &&
              !event.altKey &&
              event.key === "/"
            ) {
              event.preventDefault();
              openBlockMenuAtSelectionRef.current(view);
              return true;
            }
            return false;
          },
        }),
      ),
      EditorView.updateListener.of((update) => {
        if (update.docChanged) {
          syncSlashBlockMenuRef.current(update.view);
        }
        if (update.selectionSet || update.docChanged || update.viewportChanged) {
          syncInlineToolbarRef.current(update.view);
        }
        if (update.selectionSet || update.docChanged) {
          syncPreviewToCaretRef.current(update.view);
        }
      }),
      // These features' keys follow the standard keys, as they always have.
      keymap.of([...closeBracketsKeymap, ...searchKeymap, ...foldKeymap]),
    ],
    [imageUploadOptions, t],
  );
  const keyBindings = useMemo(
    () => [
      indentWithTab,
      {
        key: "Mod-s",
        run() {
          saveRef.current();
          return true;
        },
        preventDefault: true,
      },
      ...(EDITOR_COMMANDS as readonly EditorCommand[])
        .filter((command) => command.shortcut)
        .map((command) => ({
          key: editorShortcutCodeMirrorKey(command.shortcut!),
          run(view: EditorViewType) {
            return commandRef.current(command.id, view);
          },
          preventDefault: true,
        })),
    ],
    [],
  );
  const contextActiveNodeId = useMemo(
    () => contextTree.find((node) => node.target_id === page?.id)?.id ?? null,
    [contextTree, page?.id],
  );
  const editorBreadcrumbItems = useMemo<BreadcrumbItem[]>(() => {
    const contextLabel = t("editor.rail.context", { defaultValue: "Context" });
    const contextRootHref = workspacePath(routeWorkspaceId, "context");
    if (mode === "create") {
      return targetBreadcrumbs({
        basePath: contextRootHref,
        workspaceId: routeWorkspaceId,
        rootLabel: contextLabel,
        nodes: contextTree,
        targetNodeId: destinationNodeId,
        childLabel:
          title.trim() || createInitialTitle || t("editor.breadcrumbNewPage", { defaultValue: "New page" }),
      });
    }
    return targetBreadcrumbs({
      basePath: contextRootHref,
      workspaceId: routeWorkspaceId,
      rootLabel: contextLabel,
      nodes: contextTree,
      targetId: page?.id ?? null,
      targetNodeId: contextActiveNodeId,
      fallbackLabel:
        title.trim() || slug || t("editor.breadcrumbPageFallback", { defaultValue: "Page" }),
    });
  }, [
    contextActiveNodeId,
    contextTree,
    createInitialTitle,
    destinationNodeId,
    mode,
    page?.id,
    routeWorkspaceId,
    slug,
    t,
    title,
  ]);
  const destinationOptions = useMemo(
    () =>
      contextTree.filter(
        (node) =>
          node.can_have_children &&
          (!contextActiveNodeId ||
            (node.id !== contextActiveNodeId &&
              !isTreeDescendant(node, contextActiveNodeId, contextTree))),
      ),
    [contextActiveNodeId, contextTree],
  );
  const hasPersistedPage = Boolean(page);
  const currentDraft: DraftSnapshot = {
    aliases: pageMetadata.aliases,
    body,
    destinationNodeId,
    icon: pageMetadata.icon,
    pageType: pageMetadata.type,
    slug: pageSlug,
    tags: pageMetadata.tags,
    title,
  };
  const hasUnsavedChanges = editorRevision > acknowledgedRevision;
  const saveState: SaveState = conflict
    ? "conflict"
    : saveError
      ? "error"
      : inFlightRevision !== null
        ? editorRevision > inFlightRevision
          ? "saving_with_newer_edits"
          : "saving"
        : hasUnsavedChanges
          ? "dirty"
          : "clean";
  const hasUnpublishedChanges =
    hasUnsavedChanges || (Boolean(page) && publicationState !== "published" && draftContainsChanges);
  const hasDismissalRisk = hasUnpublishedChanges || hasPendingImageUpload;
  // Leaving sends nothing more: the message says what is not saved yet.
  const dismissalRiskMessage = hasPendingImageUpload
    ? discardPendingUploadsMessage
    : hasUnsavedChanges
      ? discardUnsavedChangesMessage
      : discardChangesMessage;
  const reloadDiscardWarning = hasUnsavedChanges ? t("editor.reloadDiscardsUnsavedChanges") : null;
  const navigationBlocker = useBlocker(({ nextLocation }) => {
    if (!hasDismissalRisk || navigationConfirmedRef.current) return false;
    const { pathname, search } = nextLocation;
    const next = matchBrowserRoute(pathname);
    const editorRoute = mode === "edit" ? BROWSER_ROUTES.context_page_edit : BROWSER_ROUTES.context_page_new;
    if (
      next?.route !== editorRoute ||
      next.params.workspaceId !== routeWorkspaceId ||
      (next.params.pageId ?? "") !== pageId ||
      !isSafeBrowserQuery(search, pathname)
    ) {
      return true;
    }

    // Presentation parameters and fragments keep the current editor. These
    // parameters identify a different version or reload the create form.
    const params = new URLSearchParams(search);
    return params.get("version_id") !== searchParams.get("version_id") ||
      params.get("start_from") !== searchParams.get("start_from") ||
      (mode === "create" && (
        params.get("parent") !== createParentNodeId ||
        normalizeInitialTitle(params.get("title")) !== createInitialTitle
      ));
  });
  const canSave =
    isEditorReady &&
    !referenceRetryAvailable &&
    title.trim().length > 0 &&
    !inputTextError(title, TITLE_MAX_LENGTH) &&
    normalizedSlug.length > 0 &&
    !aliasValidationMessage &&
    !hasPendingImageUpload &&
    (mode === "edit" || destinationOptions.length === 0 || Boolean(destinationNodeId));
  const missingTitle = title.trim().length === 0 || normalizedSlug.length === 0;
  const titleValidationMessage = !titleValidationRequested
    ? null
    : title.trim().length === 0
      ? t("editor.saveBlockedTitle", {
          defaultValue: "Add a title before saving.",
        })
      : title !== title.trim()
        ? t("editor.titleWhitespaceHint", {
            defaultValue: "Leading and trailing spaces are removed when saving.",
          })
        : null;
  const missingDestination =
    mode === "create" && destinationOptions.length > 0 && !destinationNodeId;
  const saveBlockedReason = referenceRetryAvailable ? t("references.retryRequired") : !isEditorReady
    ? null
    : missingTitle
      ? t("editor.saveBlockedTitle", {
          defaultValue: "Add a title before saving.",
        })
      : aliasValidationMessage
        ? t("editor.saveBlockedAliases", {
            defaultValue: "Fix the aliases before saving.",
          })
        : hasPendingImageUpload
          ? t("editor.saveBlockedUpload", {
              defaultValue:
                "Retry or remove every unresolved image upload before saving.",
            })
          : missingDestination
            ? t("editor.saveBlockedDestination", {
                defaultValue: "Choose a destination before saving.",
              })
            : null;
  const hasPreparedPublication = Boolean(workspaceId && page && pendingPublication(publicationKey(workspaceId, page.id)));
  const canPublishFromEditor =
    canSave &&
    stalePublishState === "idle" &&
    (saveState === "dirty" || (saveState === "error" && hasPreparedPublication) ||
      (saveState === "clean" && publicationState !== "published"));
  // The review open on this draft, as loaded. Saving an edit withdraws it, so
  // only an unchanged draft is approved by Publish.
  const editorOpenReviewId = editorReview && page && editorReview.versionId === page.version_id
    ? editorReview.reviewId
    : null;
  // Publishing approves the draft's open review, edited or not.
  const editorPublishLabel = editorOpenReviewId
    ? t("context:versionBar.approvePublish")
    : undefined;
  // What Publish would write while the draft is saved: the draft itself, or
  // its merge with a published version that moved on. Shown beside Publish.
  const editorMergeKey = workspaceId && page && page.version_status === "draft" && saveState === "clean"
    ? `${workspaceId}:${page.id}:${page.version_id}:${page.editing_revision}:${page.references_hash ?? ""}:${page.current_published_version_id ?? ""}:${editorMergeReload}`
    : null;
  useEffect(() => {
    if (!editorMergeKey || !workspaceId || !page) return;
    // A superseded read is left to finish and ignored: it is a cheap read,
    // and cancelling it on every keystroke-driven state change would only
    // add aborted requests.
    let active = true;
    void previewPageMerge(workspaceId, page.id, page.version_id)
      .then((value) => { if (active) setEditorMergePreview({ key: editorMergeKey, value }); })
      .catch(() => undefined);
    return () => {
      active = false;
    };
    // The key carries every value the read depends on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editorMergeKey]);
  const shownEditorMerge = editorMergePreview?.value && editorMergePreview.value.version_id === page?.version_id
    ? editorMergePreview.value
    : null;
  // Async publish paths read what the screen last committed.
  useLayoutEffect(() => {
    editorMergePreviewRef.current = shownEditorMerge;
    editorOpenReviewIdRef.current = editorOpenReviewId;
  }, [editorOpenReviewId, shownEditorMerge]);
  // Existing drafts use server eligibility; a commit first starts a draft on request.
  // Only a draft holds changes to review; with nothing changed there is none.
  const canRequestReview = canSave && saveState === "clean" && !conflict &&
    page?.version_status === "draft" && Boolean(page.can_submit_for_review);
  const activeEditorMode =
    singlePaneViewport && editorMode === "split" ? "source" : editorMode;
  const showSourcePane = activeEditorMode !== "reading";

  useEffect(() => {
    if (aliasValidationMessage) setShowAdvancedProperties(true);
  }, [aliasValidationMessage]);
  const showPreviewPane = activeEditorMode !== "source";
  const citationLocators = useMemo(() => [...new Set(inlineReferences.map((item) => item.href))], [inlineReferences]);
  const receivePreviewReferences = useCallback((references: ReferenceView[]) => {
    if (!workspaceId || referenceCacheScopeRef.current !== referenceCacheScope) return;
    setInlineReferenceCache((previous) => {
      if (referenceCacheScopeRef.current !== referenceCacheScope) return previous;
      const merged = new Map((previous.scope === referenceCacheScope ? previous.entries : []).map((item) => [referenceKey(item), item]));
      for (const reference of references) {
        const locator = reference.occurrences?.[0]?.href;
        const authored = locator ? referenceTarget(locator, workspaceId) : null;
        const value = authored ? { ...reference, target_id: authored.target_id } : reference;
        merged.set(referenceKey(value), value);
      }
      return { scope: referenceCacheScope, entries: [...merged.values()] };
    });
  }, [workspaceId, referenceCacheScope]);
  const previewLinks = useLinkTargetPreview({
    actorId,
    body,
    enabled: isEditorReady && (showPreviewPane || citationLocators.length > 0),
    initialTargets: page?.link_targets,
    sourcePageId: page?.id ?? null,
    sourceVersionId: page?.version_id ?? null,
    workspaceId,
    citationLocators,
    onReferences: receivePreviewReferences,
  });
  const previewLinkTargets = previewLinks.targets;
  const reportLinks = previewLinks.reportLinks;
  const reportPreviewLinks = useCallback((locators: string[]) => {
    reportLinks([...new Set([...locators, ...citationLocators])]);
  }, [citationLocators, reportLinks]);
  useEffect(() => { if (!showPreviewPane) reportPreviewLinks([]); }, [showPreviewPane, reportPreviewLinks]);
  const editorLayout = activeEditorMode;
  const blockMenuOpen = blockMenuTrigger !== null;
  const filteredBlockEntries = useMemo(
    () => filterBlockEntries(blockMenuQuery),
    [blockMenuQuery],
  );
  const focusModeLabel = focusMode
    ? t("editor.exitFocusMode", { defaultValue: "Exit focus mode (Ctrl+Shift+O)" })
    : t("editor.enterFocusMode", { defaultValue: "Enter focus mode (Ctrl+Shift+O)" });
  const [formatting, setFormatting] = useState(false);
  const fenceFinding = useMemo(() => findUnclosedCodeFence(body), [body]);
  const shortcutGroups = useMemo(
    () => {
      const registered = (EDITOR_COMMANDS as readonly EditorCommand[]).filter(
        (command) => command.shortcut,
      );
      const commandItems = (ids: readonly EditorCommandId[]) => registered
        .filter((command) => ids.includes(command.id))
        .map((command) => ({
          keys: command.shortcut?.display.split("+") ?? [],
          action: t(command.labelKey, { defaultValue: command.fallbackLabel }),
        }));
      return [
        {
          label: t("editor.shortcut.groupNavigation"),
          items: [
            { action: t("editor.shortcutSaveDraft"), keys: ["Ctrl/Cmd", "S"] },
            { action: t("editor.shortcut.modeSwitch"), keys: ["Ctrl/Cmd", "E"] },
            { action: t("editor.shortcut.splitMode"), keys: ["Ctrl/Cmd", "\\"] },
            ...(compactChrome
              ? []
              : [{ action: t("editor.shortcut.focusMode"), keys: ["Ctrl/Cmd", "Shift", "O"] }]),
            { action: t("editor.shortcut.showPanel"), keys: ["?"] },
          ],
        },
        {
          label: t("editor.shortcut.groupInsert"),
          items: [
            { action: t("editor.shortcut.blockMenu"), keys: ["Ctrl/Cmd", "/"] },
            ...commandItems(["link", "wikilink", "citation", "comment"]),
          ],
        },
        {
          label: t("editor.shortcut.groupFormat"),
          items: commandItems([
            "undo",
            "redo",
            "heading",
            "bold",
            "italic",
            "strikethrough",
            "inline-code",
            "code-block",
            "ordered-list",
            "bulleted-list",
            "task-list",
          ]),
        },
      ];
    },
    [compactChrome, t],
  );

  useLayoutEffect(() => {
    if (showSourcePane) {
      editorViewRef.current?.requestMeasure();
    }
  }, [showSourcePane]);
  // I8: a ref mirroring the live body so handleFormatNow can detect keystrokes
  // typed during the /lint/format round-trip and avoid clobbering them.
  const bodyRef = useRef(body);
  useEffect(() => {
    bodyRef.current = body;
  }, [body]);

  /** Shows a server draft's content in the editor (does not mark it saved). */
  const showEditorContent = useCallback(({ draft, metadata }: EditorContent) => {
    frontmatterExtraLinesRef.current = metadata.extraLines;
    setPageIcon(metadata.icon);
    setPageType(metadata.type);
    setTagInput(metadata.tags);
    setAliasInput(metadata.aliases);
    setTitle(draft.title);
    setPageSlug(draft.slug);
    bodyRef.current = draft.body;
    setBody(draft.body);
    setDestinationNodeId(draft.destinationNodeId);
  }, []);

  /** Records a draft as the last saved state the editor compares against. */
  const markEditorContentSaved = useCallback((draft: DraftSnapshot) => {
    lastSavedRef.current = draft;
    lastSavedFingerprintRef.current = draftSaveFingerprint(draft, frontmatterExtraLinesRef.current);
  }, []);

  function markDraftMutation() {
    const nextRevision = editorRevisionRef.current + 1;
    editorRevisionRef.current = nextRevision;
    setEditorRevision(nextRevision);
    return nextRevision;
  }

  function acknowledgeEditorRevision(revision: number) {
    const nextAcknowledgedRevision = Math.max(
      acknowledgedRevisionRef.current,
      revision,
    );
    acknowledgedRevisionRef.current = nextAcknowledgedRevision;
    setAcknowledgedRevision(nextAcknowledgedRevision);
    if (revision > 0) setDraftContainsChanges(true);
  }

  function acknowledgeCurrentEditorRevision() {
    acknowledgeEditorRevision(editorRevisionRef.current);
  }

  function updateInFlightRevision(revision: number | null) {
    inFlightRevisionRef.current = revision;
    setInFlightRevision(revision);
  }

  function updateAuthoredBody(nextBody: string) {
    if (bodyRef.current === nextBody) {
      return;
    }
    bodyRef.current = nextBody;
    setBody(nextBody);
    markDraftMutation();
  }

  // F2d: on-demand "Format now" — normalize the body via the server formatter
  // and mark the editor dirty so the change is saved like any other edit.
  async function handleFormatNow() {
    if (!workspaceId || formatting) {
      return;
    }
    const source = bodyRef.current;
    if (!source.trim()) {
      return;
    }
    setFormatting(true);
    try {
      const formatted = await normalizeMarkdownApi(workspaceId, source);
      // I8: the user kept typing during the round-trip — the buffer moved, so
      // don't overwrite their keystrokes with a stale-source format.
      if (bodyRef.current !== source) {
        return;
      }
      if (formatted === source) {
        setStatus(
          t("editor.formatNoChanges", {
            defaultValue: "Already formatted — no changes.",
          }),
        );
        return;
      }
      updateAuthoredBody(formatted);
    } catch {
      setStatus(
        t("editor.formatFailed", {
          defaultValue: "Could not format the document.",
        }),
      );
    } finally {
      setFormatting(false);
    }
  }

  useEffect(() => {
    isEditorMountedRef.current = true;
    return () => {
      isEditorMountedRef.current = false;
      clearAutoSaveTimer(autoSaveTimerRef);
      editorGenerationRef.current += 1;
      invalidateAllImageUploads(imageUploadOptions);
    };
  }, [imageUploadOptions]);

  // Read once per question: a merge the draft moved past since is refused
  // and read again, so nothing is read on every save meanwhile.
  const startMergeTarget = conflict?.kind === "slot"
    ? { draftVersionId: conflict.draftVersionId, commitVersionId: conflict.commitVersionId }
    : startOffer && !conflict && page?.version_status === "draft"
      ? { draftVersionId: page.version_id, commitVersionId: startOffer.commitVersionId }
      : null;
  const startMergeKey = startMergeTarget && workspaceId && page
    ? JSON.stringify([workspaceId, page.id, startMergeTarget.draftVersionId, startMergeTarget.commitVersionId,
      page.references_hash, startMergeReload])
    : null;
  useEffect(() => {
    if (!startMergeKey) {
      setStartMergePreview(null);
      return;
    }
    const [workspace, pageId, draftVersionId, commitVersionId] = JSON.parse(startMergeKey) as string[];
    let current = true;
    setStartMergePreview({ key: startMergeKey, status: "loading" });
    previewPageMerge(workspace, pageId, draftVersionId, { commitVersionId, purpose: "bring_in" }).then(
      (value) => { if (current) setStartMergePreview({ key: startMergeKey, status: "ready", value }); },
      () => { if (current) setStartMergePreview({ key: startMergeKey, status: "error" }); },
    );
    return () => { current = false; };
  }, [startMergeKey]);
  const shownStartMerge = startMergePreview?.key === startMergeKey ? startMergePreview : null;
  const startMergeReady = shownStartMerge?.status === "ready" ? shownStartMerge.value ?? null : null;
  const startMergeReferenceLimit = startMergeReady?.reference_limit;
  const startMergeView = shownStartMerge?.status === "error" ? (
    <div>
      {t("editor.startOfferLoadError")}{" "}
      <button className="text-button" onClick={() => setStartMergeReload((value) => value + 1)} type="button">
        {t("context:versionBar.mergeRetry")}
      </button>
    </div>
  ) : startMergeReferenceLimit ? (
    <div>{formatContextMergeReferenceLimit(tContext, startMergeReferenceLimit)}</div>
  ) : startMergeReady?.kind === "conflict" ? (
    <div>{t("editor.startOfferConflict", { count: mergeOverlapCount(startMergeReady) })}</div>
  ) : startMergeReady?.result ? (
    <div className="editor-merge-result">
      <details>
        <summary>{t("context:versionBar.mergeShowResult")}</summary>
        <MarkdownView body={startMergeReady.result.body_md} references={startMergeReady.result_references ?? undefined}
          workspaceId={workspaceId ?? undefined} />
      </details>
    </div>
  ) : null;

  useLayoutEffect(() => {
    const nextAuthorityKey = uploadAuthorityKeyOf(actorId, workspaceId, page?.id);
    pageIdRef.current = page?.id ?? null;
    baseVersionIdRef.current = page?.version_id ?? null;
    workspaceIdRef.current = workspaceId;
    if (uploadAuthorityKeyRef.current === null) {
      actorIdRef.current = actorId;
      uploadAuthorityKeyRef.current = nextAuthorityKey;
      return;
    }
    if (uploadAuthorityKeyRef.current === nextAuthorityKey) {
      return;
    }
    if (actorIdRef.current !== actorId) {
      actorSessionGenerationRef.current += 1;
      actorIdRef.current = actorId;
    }
    editorGenerationRef.current += 1;
    uploadAuthorityKeyRef.current = nextAuthorityKey;
    pageCreationPromiseRef.current = null;
    invalidateAllImageUploads(imageUploadOptions);
    if (editorViewRef.current) {
      clearEditorUploadSlots(editorViewRef.current);
    }
    setImageUploadEntries([]);
    setMediaContentUrls({});
  }, [
    actorId,
    imageUploadOptions,
    page?.id,
    page?.version_id,
    routeVersionKey,
    uploadAuthorityKeyOf,
    workspaceId,
  ]);

  useEffect(() => {
    if (focusMode) {
      document.body.dataset.focusMode = "true";
      setPropertiesOpen(false);
    } else {
      delete document.body.dataset.focusMode;
    }
    return () => {
      delete document.body.dataset.focusMode;
    };
  }, [focusMode]);

  const fitTitleHeight = useCallback(() => {
    const titleElement = titleRef.current;
    if (!titleElement) {
      return;
    }
    titleElement.style.height = "auto";
    const nextHeight = Math.min(
      Math.max(titleElement.scrollHeight, TITLE_TEXTAREA_MIN_HEIGHT),
      TITLE_TEXTAREA_MAX_HEIGHT,
    );
    titleElement.style.height = `${nextHeight}px`;
    titleElement.style.overflowY =
      titleElement.scrollHeight > TITLE_TEXTAREA_MAX_HEIGHT ? "auto" : "hidden";
  }, []);

  useLayoutEffect(() => {
    fitTitleHeight();
  }, [compactChrome, compactTitleInBarViewport, fitTitleHeight, title]);

  useEffect(() => {
    if (!propertiesOpen) {
      return;
    }

    function handlePointerDown(event: PointerEvent) {
      const target = event.target;
      if (!(target instanceof Node)) {
        return;
      }
      if (
        propertiesPopoverRef.current?.contains(target) ||
        propertiesButtonRef.current?.contains(target) ||
        propertiesDestinationMenuRef.current?.contains(target)
      ) {
        return;
      }
      setPropertiesOpen(false);
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key !== "Escape") {
        return;
      }
      const target = event.target;
      if (target instanceof Node && propertiesDestinationMenuRef.current?.contains(target)) {
        return;
      }
      event.preventDefault();
      setPropertiesOpen(false);
      propertiesButtonRef.current?.focus();
    }

    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown, true);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown, true);
    };
  }, [propertiesOpen]);

  useLayoutEffect(() => {
    if (!propertiesOpen) {
      setPropertiesPopoverPosition(null);
      return;
    }
    const reference = propertiesButtonRef.current;
    const floating = propertiesPopoverRef.current;
    if (!reference || !floating) {
      return;
    }
    let disposed = false;
    const update = () => {
      void computePosition(reference, floating, {
        middleware: [
          offset(8),
          flip({
            fallbackPlacements: ["bottom-start", "right-start"],
            padding: 12,
          }),
          shift({ padding: 12 }),
        ],
        placement: "bottom-end",
        strategy: "fixed",
      }).then(({ x, y }) => {
        if (!disposed) {
          setPropertiesPopoverPosition(clampFloatingElementPosition(x, y, floating));
        }
      });
    };
    const cleanup = autoUpdate(reference, floating, update);
    update();
    return () => {
      disposed = true;
      cleanup();
    };
  }, [propertiesOpen]);

  useEffect(() => {
    pagesRef.current = pages;
  }, [pages]);

  useEffect(() => {
    sourceSuggestionsRef.current = sourceSuggestions;
  }, [sourceSuggestions]);

  useLayoutEffect(() => {
    editablePageRef.current = page;
    pageIdRef.current = page?.id ?? null;
    baseVersionIdRef.current = page?.version_id ?? null;
  }, [page]);

  useEffect(() => {
    if (!page?.version_id) {
      return;
    }
    // A version transition (new page, publish, or an alternative fork) makes
    // any cached upload content URL from the previous version no longer
    // authoritative -- callers fall back to contextMediaPageVersionContentUrl
    // for the current version instead.
    setMediaContentUrls({});
  }, [page?.version_id]);

  useEffect(() => {
    workspaceIdRef.current = workspaceId;
  }, [workspaceId]);

  useEffect(() => {
    destinationNodeIdRef.current = destinationNodeId;
  }, [destinationNodeId]);

  useEffect(() => {
    contextMediaCapabilitiesRef.current = contextMediaCapabilities;
  }, [contextMediaCapabilities]);

  useEffect(() => {
    latestDraftRef.current = {
      aliases: pageMetadata.aliases,
      body,
      destinationNodeId,
      icon: pageMetadata.icon,
      pageType: pageMetadata.type,
      slug: pageSlug,
      tags: pageMetadata.tags,
      title,
    };
  }, [body, destinationNodeId, pageMetadata, pageSlug, title]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setIsEditorReady(false);
      setPageLoadState("loading");
      setStatus(null);
      setConflict(null);
      setStalePublishState("idle");
      setSaveError(false);
      updateInFlightRevision(null);
      acknowledgedRevisionRef.current = editorRevisionRef.current;
      setAcknowledgedRevision(editorRevisionRef.current);
      setTitleValidationRequested(false);
      setPage(null);
      setDraftContainsChanges(false);
      pageIdRef.current = null;
      shownReferencesHashRef.current = null;
      pageCreationPromiseRef.current = null;
      contextMediaCapabilitiesRef.current = PENDING_CONTEXT_MEDIA_CAPABILITIES;
      mediaUploadCapabilityCurrentRef.current = false;
      setContextMediaCapabilities(PENDING_CONTEXT_MEDIA_CAPABILITIES);
      setMediaUploadCapabilityState("loading");
      setImageUploadBatches([]);
      setMediaContentUrls({});
      setMediaManagerOpen(false);
      workspaceIdRef.current = null;
      setWorkspaceId(null);
      setWorkspaceSlug(null);
      setEditorPreferenceKey(null);
      setSourceSuggestions([]);
      setTagQuery("");
      setTagSuggestions([]);
      navigationConfirmedRef.current = false;
      slugTouchedRef.current = mode === "edit";
      setTitle("");
      setPageSlug(mode === "edit" ? slug : "");
      bodyRef.current = "";
      setBody("");
      resetPageMetadata([]);
      setDestinationNodeId("");
      setPublicationState(mode === "create" ? "never-published" : "published");
      setFencePublishPrompt(null);
      reviewEditCompletedRef.current = false;
      lastSavedRef.current = emptyDraft(mode, slug);
      const workspaceResponse = await listWorkspaces();
      const selectedWorkspaceId = routeWorkspaceId;
      const selectedWorkspace =
        workspaceResponse.data.workspaces.find(
          (workspace) => workspace.id === selectedWorkspaceId,
        ) ?? null;
      const selectedWorkspaceSlug = selectedWorkspace?.slug ?? null;
      setWorkspaceVisibility(selectedWorkspace?.visibility ?? "private");
      setWorkspaceRole(selectedWorkspace?.role ?? null);
      const [listResult, treeResult, sourceResult, mediaCapabilitiesResult] = await Promise.all([
        selectedWorkspaceId
          ? listPages(selectedWorkspaceId)
          : Promise.resolve({ data: [] as PageSummary[], next_cursor: null }),
        selectedWorkspaceId
          ? listTree(selectedWorkspaceId, "context")
          : Promise.resolve([] as TreeNodePayload[]),
        selectedWorkspaceId
          ? loadSourceSuggestions(selectedWorkspaceId)
          : Promise.resolve({ sources: [] as LibraryItemSummary[], warning: null }),
        selectedWorkspaceId
          ? getContextMediaCapabilities(selectedWorkspaceId)
              .then((capabilities) => ({
                capabilities,
                current: contextMediaCapabilitiesAreCurrent(capabilities),
              }))
              .catch(() => ({
                capabilities: PENDING_CONTEXT_MEDIA_CAPABILITIES,
                current: false,
              }))
          : Promise.resolve({
              capabilities: PENDING_CONTEXT_MEDIA_CAPABILITIES,
              current: false,
            }),
      ]);
      if (cancelled) return;
      const contextNodes = Array.isArray(treeResult) ? treeResult : [];
      const sources = sourceResult.sources;
      const mediaCapabilities = mediaCapabilitiesResult.capabilities;
      if (mode === "edit" && selectedWorkspaceSlug) {
        const preferenceKey = `dtxwiki:editor:${selectedWorkspaceSlug}:${slug}`;
        const preference = readEditorPreference(preferenceKey);
        setEditorMode(preference.mode);
        setSplitPercent(preference.splitPercent);
        setEditorPreferenceKey(preferenceKey);
      }
      pagesRef.current = listResult.data;
      sourceSuggestionsRef.current = sources;
      workspaceIdRef.current = selectedWorkspaceId;
      contextMediaCapabilitiesRef.current = mediaCapabilities;
      mediaUploadCapabilityCurrentRef.current = mediaCapabilitiesResult.current;
      setWorkspaceSlug(selectedWorkspaceSlug);
      setWorkspaceId(selectedWorkspaceId);
      setContextMediaCapabilities(mediaCapabilities);
      setMediaUploadCapabilityState(
        mediaCapabilitiesResult.current ? "ready" : "error",
      );
      setPages(listResult.data);
      setSourceSuggestions(sources);
      if (sourceResult.warning) {
        setStatus(translationRef.current("references.suggestionsUnavailable"));
      }
      setContextTree(contextNodes);
      if (mode === "create") {
        sessionVersionIdRef.current = null;
        const defaultDestination = chooseCreateDestination(
          contextNodes,
          createParentNodeId,
        );
        // Expand only the resolved destination's ancestor chain — the path the
        // new page actually lands in — collapsing the rest. Keying off the
        // resolved destination (not the raw parentNodeId param) keeps the
        // selected path open even when the param is absent or invalid and we
        // fall back to a default destination (item 23 follow-up).
        setContextExpandedNodeIds(
          ancestorPathNodeIds(contextNodes, defaultDestination),
        );
        setTitle(createInitialTitle);
        setPageSlug(createInitialTitle ? slugify(createInitialTitle) : "");
        setDestinationNodeId(defaultDestination);
        if (createInitialTitle) {
          markDraftMutation();
        }
        lastSavedRef.current = {
          aliases: [],
          body: "",
          destinationNodeId: defaultDestination,
          icon: DEFAULT_PAGE_METADATA.icon,
          pageType: DEFAULT_PAGE_METADATA.type,
          slug: "",
          tags: [],
          title: "",
        };
      }
      if (mode === "edit") {
        if (selectedWorkspaceId) {
          const pendingKey = publicationKey(selectedWorkspaceId, pageId);
          const command = pendingPublication(pendingKey);
          if (command) {
            try {
              const recovered = await executePreparedPagePublication(selectedWorkspaceId, pageId, command);
              clearPendingPublication(pendingKey);
              if (cancelled) return;
              navigationConfirmedRef.current = true;
              navigate(contextPageHref(selectedWorkspaceId, recovered.page.id), { replace: true,
                state: { contextPublishNotice: { kind: recovered.warnings.some((warning) => warning.code === "published_with_findings") ? "published_with_findings" : "published" } } });
              return;
            } catch (error) {
              if (error instanceof ApiError && error.status >= 400 && error.status < 500) clearPendingPublication(pendingKey);
              else throw error;
            }
          }
        }
        const entry = selectedWorkspaceId
          ? await readEditablePage(selectedWorkspaceId, pageId, {
            versionId: selectedEditVersionId, startFrom: startFromVersionId,
          })
          : null;
        if (cancelled) return;
        const loaded = entry?.page ?? null;
        if (!loaded) {
          setPageLoadState("not_found");
          setStatus(translationRef.current("editor.notFound"));
          setIsEditorReady(true);
          return;
        }
        const content = editorContentOf(serverDraftOf(loaded), contextNodes);
        const restoredPublication = readPagePublicationState(loaded);
        if (cancelled) return;
        // Expand the edited page's actual path so the tree opens to it. The
        // create-only parentNodeId param is null in edit mode, which previously
        // left ancestorPathNodeIds empty and collapsed the selected path
        // (item 23 follow-up).
        setContextExpandedNodeIds(
          ancestorPathNodeIds(contextNodes, content.draft.destinationNodeId),
        );
        sessionVersionIdRef.current = restoredPublication.sessionVersionId;
        setPublicationState(restoredPublication.state);
        pageIdRef.current = loaded.id;
        setPage(loaded);
        setEditorReview(openReviewOf(loaded));
        setDraftContainsChanges(loaded.version_status === "draft");
        draftBaseSnapshotRef.current = draftBaseSnapshotOf(loaded);
        shownReferencesHashRef.current = loaded.references_hash ?? "";
        if (!startFromVersionId || loaded.version_status === "draft") {
          const url = new URL(window.location.href);
          url.searchParams.set("version_id", loaded.version_id);
          // The start opened its slot's shared draft: reopening edits it.
          url.searchParams.delete("start_from");
          window.history.replaceState(window.history.state, "", url);
        }
        setStartOffer(entry?.startOffer ?? null);
        leaveReviewLinkUnlessHeld(loaded);
        const joinedNo = entry?.joined?.versionNo ?? null;
        if (!entry?.ended && entry?.joined) {
          setStatus(joinedNo != null
            ? translationRef.current("editor.joinedDraft", { version: joinedNo })
            : translationRef.current("editor.joinedLatestDraft"));
        }
        if (entry?.ended) {
          setStatus(translationRef.current("editor.endedDraftOpened", {
            reason: translationRef.current(`editor.endedDraftReason.${entry.ended.closed_reason ?? "discarded"}`),
            opened: loaded.version_status !== "draft"
              ? translationRef.current("editor.openedPublished")
              : joinedNo != null
                ? translationRef.current("editor.openedDraft", { version: joinedNo })
                : translationRef.current("editor.openedLatestDraft"),
          }));
        }
        showEditorContent(content);
        markEditorContentSaved(content.draft);
        acknowledgedRevisionRef.current = editorRevisionRef.current;
        setAcknowledgedRevision(editorRevisionRef.current);
      }
      setPageLoadState("ready");
      setIsEditorReady(true);
    }
    load().catch((exc: unknown) => {
      if (!cancelled) {
        if (exc instanceof PageEditingUnavailableError) {
          setPageLoadState("read_only");
          setStatus(null);
          setIsEditorReady(true);
          return;
        }
        if (exc instanceof ApiError && [403, 404, 422].includes(exc.status)) {
          setPageLoadState("not_found");
          setStatus(translationRef.current("editor.notFound"));
          setIsEditorReady(true);
          return;
        }
        setPageLoadState("error");
        // Never expose a cleared editor after a failed page read: it looks like
        // a valid empty page and lets a user overwrite content they never saw.
        // The dedicated error branch below is intentionally non-editable and
        // uses localized copy rather than a raw server message.
        setStatus(null);
        setIsEditorReady(true);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [createInitialTitle, createParentNodeId, mode, pageId, routeWorkspaceId, slug, selectedEditVersionId, startFromVersionId, publicationKey, pendingPublication, clearPendingPublication, navigate, showEditorContent, markEditorContentSaved, leaveReviewLinkUnlessHeld]);

  useEffect(() => {
    if (mode === "create") {
      setEditorMode("source");
    }
  }, [mode]);

  useEffect(() => {
    function updateResponsiveViewports() {
      setSinglePaneViewport(isSinglePaneEditorViewport());
      setStackedSplitViewport(isStackedSplitEditorViewport());
      setCompactActionBarViewport(isCompactActionBarViewport());
      setContextRailDrawerViewport(isContextRailDrawerViewport());
      setCompactEditorViewport(isCompactEditorViewport());
      setCompactTitleInBarViewport(isCompactTitleInBarViewport());
    }
    updateResponsiveViewports();
    window.addEventListener("resize", updateResponsiveViewports);
    // Attaching or removing a mouse changes the primary pointer without a resize.
    const coarsePointer = window.matchMedia?.(COARSE_POINTER_QUERY);
    coarsePointer?.addEventListener?.("change", updateResponsiveViewports);
    return () => {
      window.removeEventListener("resize", updateResponsiveViewports);
      coarsePointer?.removeEventListener?.("change", updateResponsiveViewports);
    };
  }, []);

  useEffect(() => {
    if (!compactChrome) {
      return undefined;
    }
    const { body } = document;
    const visualViewport = window.visualViewport;
    body.dataset.compactEditor = "true";
    function fitToVisualViewport() {
      // Pinch zoom also shrinks the visual viewport; only a keyboard should
      // resize the editor.
      if (!visualViewport || visualViewport.scale > 1.01) {
        return;
      }
      body.style.setProperty("--editor-visual-height", `${visualViewport.height}px`);
      body.style.setProperty("--editor-visual-top", `${visualViewport.offsetTop}px`);
      setCompactKeyboardOpen(
        window.innerHeight - visualViewport.height >= COMPACT_KEYBOARD_MIN_HEIGHT,
      );
    }
    fitToVisualViewport();
    visualViewport?.addEventListener("resize", fitToVisualViewport);
    visualViewport?.addEventListener("scroll", fitToVisualViewport);
    return () => {
      visualViewport?.removeEventListener("resize", fitToVisualViewport);
      visualViewport?.removeEventListener("scroll", fitToVisualViewport);
      delete body.dataset.compactEditor;
      body.style.removeProperty("--editor-visual-height");
      body.style.removeProperty("--editor-visual-top");
      setCompactKeyboardOpen(false);
    };
  }, [compactChrome]);

  useEffect(() => {
    if (!compactKeyboardOpen) {
      return undefined;
    }
    // The editor just got shorter; keep the caret line above the keyboard.
    const frame = window.requestAnimationFrame(() => {
      const view = editorViewRef.current;
      if (view?.hasFocus) {
        view.dispatch({
          effects: EditorView.scrollIntoView(view.state.selection.main.head, { y: "nearest" }),
        });
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [compactKeyboardOpen]);

  useEffect(() => {
    if (!compactChrome) {
      setOverflowOpen(false);
    }
  }, [compactChrome]);

  useEffect(() => {
    if (!contextRailUsesDrawer || focusMode) {
      closeContextRail();
    }
  }, [closeContextRail, contextRailUsesDrawer, focusMode]);

  useMobileModalFocus({
    active: contextRailUsesDrawer && contextRailOpen && !focusMode,
    containerRef: contextRailRef,
    onClose: closeContextRail,
    // On phones the explorer opens from the overflow button.
    restoreFocusRef: compactChrome && compactActionBarViewport
      ? compactMoreButtonRef
      : contextRailToggleRef,
  });

  useEffect(() => {
    if (mode === "create" || !editorPreferenceKey) {
      return;
    }
    writeEditorPreference(editorPreferenceKey, {
      mode: editorMode,
      splitPercent,
    });
  }, [editorMode, editorPreferenceKey, mode, splitPercent]);

  useEffect(() => {
    if (blockMenuOpen) {
      window.setTimeout(() => blockMenuSearchRef.current?.focus(), 0);
    }
  }, [blockMenuOpen]);

  useEffect(() => {
    const query = tagQuery.trim();
    if (!query || !workspaceId) {
      setTagSuggestions([]);
      return;
    }
    let cancelled = false;
    listPageTags(workspaceId, query, 12)
      .then((tags) => {
        if (!cancelled) {
          setTagSuggestions(tags);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setTagSuggestions([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [tagQuery, workspaceId]);

  useLayoutEffect(() => {
    if (!blockMenuOpen) {
      setBlockMenuPosition(null);
      return;
    }
    const view = editorViewRef.current;
    const floating = blockMenuRef.current;
    if (!view || !floating) {
      return;
    }
    const reference = blockMenuReferenceElement(view, blockMenuRangeRef.current);
    if (!reference) {
      return;
    }
    let disposed = false;
    const update = () => {
      void computePosition(reference, floating, {
        middleware: [
          offset(8),
          flip({ padding: INLINE_TOOLBAR_MARGIN }),
          shift({ padding: INLINE_TOOLBAR_MARGIN }),
        ],
        placement: "bottom-start",
        strategy: "fixed",
      }).then(({ x, y }) => {
        if (!disposed) {
          setBlockMenuPosition(clampFloatingElementPosition(x, y, floating));
        }
      });
    };
    const cleanup = autoUpdate(reference, floating, update);
    update();
    return () => {
      disposed = true;
      cleanup();
    };
  }, [blockMenuOpen, blockMenuQuery, filteredBlockEntries.length]);

  useEffect(() => {
    setHighlightedBlockIndex(0);
  }, [blockMenuQuery]);

  useEffect(() => {
    if (highlightedBlockIndex >= filteredBlockEntries.length) {
      setHighlightedBlockIndex(Math.max(0, filteredBlockEntries.length - 1));
    }
  }, [filteredBlockEntries.length, highlightedBlockIndex]);

  useEffect(() => {
    if (activeEditorMode !== "source" && blockMenuOpen) {
      closeBlockMenu();
    }
    if (activeEditorMode !== "source" && emojiPicker) {
      closeEmojiPicker();
    }
  }, [activeEditorMode, blockMenuOpen, emojiPicker]);

  useEffect(() => {
    if (activeEditorMode !== "source") {
      hideInlineToolbar();
      setActiveCommandStates({});
      closeAiInlineEdit();
    }
  }, [activeEditorMode]);

  useEffect(() => {
    hideInlineToolbar();
    setActiveCommandStates({});
    closeLinkDialog();
    closeCommentPreview();
    closeAiInlineEdit();
    closeEmojiPicker();
  }, [activeEditorMode, focusMode]);

  // The DOM side of linked scrolling only owns cache invalidation, scheduling,
  // and echo recognition. Line/offset table construction and interpolation are
  // pure functions in editorScrollMapping.ts.
  useEffect(() => {
    if (activeEditorMode !== "split" || !isEditorReady || !linkedScrolling) {
      syncPreviewToCaretRef.current = () => {};
      return;
    }
    const view = editorViewRef.current;
    const sourceEl = view?.scrollDOM ?? null;
    const previewEl = previewPaneRef.current;
    if (!view || !sourceEl || !previewEl) {
      return;
    }

    let cachedAnchors: ScrollAnchor[] | null = null;
    let scheduledFrame: number | null = null;
    let pendingSync: { pane: "source" | "preview" | "caret"; line?: number } | null = null;
    let expectedSourceScroll: { top: number; expiresAt: number } | null = null;
    let expectedPreviewScroll: { top: number; expiresAt: number } | null = null;
    let lastActivePane: "source" | "preview" = "source";
    let geometryAuthority: {
      pane: "source" | "preview";
      expiresAt: number;
    } | null = null;
    let active = true;

    function invalidateAnchors() {
      cachedAnchors = null;
      if (active && pendingSync === null) {
        geometryAuthority = {
          pane: lastActivePane,
          expiresAt: performance.now() + 250,
        };
        scheduleSync(lastActivePane);
      }
    }

    function previewAnchors() {
      if (cachedAnchors) {
        return cachedAnchors;
      }
      const previewRect = previewEl!.getBoundingClientRect();
      const spans: ScrollAnchorSpan[] = [];
      for (const element of previewEl!.querySelectorAll<HTMLElement>(
        '[data-scroll-sync-anchor="true"]',
      )) {
        const startLine = Number(element.dataset.sourceLine);
        const endLine = Number(element.dataset.sourceEndLine ?? startLine);
        if (!Number.isFinite(startLine) || !Number.isFinite(endLine)) {
          continue;
        }
        const rect = element.getBoundingClientRect();
        spans.push({
          startLine,
          endLine,
          startOffset:
            rect.top - previewRect.top - previewEl!.clientTop + previewEl!.scrollTop,
          endOffset:
            rect.bottom - previewRect.top - previewEl!.clientTop + previewEl!.scrollTop,
        });
      }
      cachedAnchors = buildAnchorTable(spans, {
        firstLine: 1,
        lastLine: view!.state.doc.lines + 1,
        topOffset: 0,
        bottomOffset: previewEl!.scrollHeight,
      });
      return cachedAnchors;
    }

    function programmaticScroll(
      pane: "source" | "preview",
      element: HTMLElement,
      target: number,
    ) {
      const previous = element.scrollTop;
      element.scrollTop = target;
      const landed = element.scrollTop;
      const expected = Math.abs(landed - previous) > 0.01
        ? { top: landed, expiresAt: performance.now() + 160 }
        : null;
      if (pane === "source") {
        expectedSourceScroll = expected;
      } else {
        expectedPreviewScroll = expected;
      }
    }

    function isExpectedEcho(pane: "source" | "preview", actual: number) {
      const expected = pane === "source"
        ? expectedSourceScroll
        : expectedPreviewScroll;
      if (!expected || performance.now() > expected.expiresAt) {
        if (pane === "source") {
          expectedSourceScroll = null;
        } else {
          expectedPreviewScroll = null;
        }
        return false;
      }
      if (Math.abs(actual - expected.top) <= 1) {
        return true;
      }
      if (pane === "source") {
        expectedSourceScroll = null;
      } else {
        expectedPreviewScroll = null;
      }
      return false;
    }

    function claimPane(pane: "source" | "preview") {
      lastActivePane = pane;
      geometryAuthority = null;
      if (pane === "source") {
        expectedSourceScroll = null;
      } else {
        expectedPreviewScroll = null;
      }
    }

    function runPendingSync() {
      const pending = pendingSync;
      pendingSync = null;
      if (!pending) {
        return;
      }
      const anchors = previewAnchors();
      if (pending.pane === "source") {
        const anchor = viewportAnchor(
          sourceEl!.scrollTop,
          sourceEl!.clientHeight,
          sourceEl!.scrollHeight,
        );
        const sourceLine = sourceOffsetToLine(
          view!,
          sourceEl!,
          anchor.contentOffset,
        );
        const previewOffset = lineToOffset(sourceLine, anchors);
        programmaticScroll(
          "preview",
          previewEl!,
          scrollTopForAnchor(
            previewOffset,
            previewEl!.clientHeight,
            previewEl!.scrollHeight,
          ),
        );
        return;
      }
      if (pending.pane === "preview") {
        const anchor = viewportAnchor(
          previewEl!.scrollTop,
          previewEl!.clientHeight,
          previewEl!.scrollHeight,
        );
        const sourceLine = offsetToLine(anchor.contentOffset, anchors);
        const sourceOffset = sourceLineToOffset(view!, sourceEl!, sourceLine);
        programmaticScroll(
          "source",
          sourceEl!,
          scrollTopForAnchor(
            sourceOffset,
            sourceEl!.clientHeight,
            sourceEl!.scrollHeight,
          ),
        );
        return;
      }
      const target = lineToOffset(pending.line ?? 1, anchors);
      const top = previewEl!.scrollTop;
      const bottom = top + previewEl!.clientHeight;
      if (target < top + 24 || target > bottom - 48) {
        programmaticScroll(
          "preview",
          previewEl!,
          Math.max(0, target - previewEl!.clientHeight * 0.25),
        );
      }
    }

    function scheduleSync(pane: "source" | "preview" | "caret", line?: number) {
      pendingSync = { pane, line };
      if (scheduledFrame !== null) {
        return;
      }
      scheduledFrame = requestAnimationFrame(() => {
        scheduledFrame = null;
        runPendingSync();
      });
    }

    function handleSourceScroll() {
      if (isExpectedEcho("source", sourceEl!.scrollTop)) {
        return;
      }
      if (
        geometryAuthority?.pane === "preview" &&
        performance.now() <= geometryAuthority.expiresAt
      ) {
        return;
      }
      claimPane("source");
      scheduleSync("source");
    }

    function handlePreviewScroll() {
      if (isExpectedEcho("preview", previewEl!.scrollTop)) {
        return;
      }
      if (
        geometryAuthority?.pane === "source" &&
        performance.now() <= geometryAuthority.expiresAt
      ) {
        return;
      }
      claimPane("preview");
      scheduleSync("preview");
    }

    function handleSourceIntent() {
      claimPane("source");
      scheduleSync("source");
    }

    function handlePreviewIntent() {
      claimPane("preview");
      scheduleSync("preview");
    }

    sourceEl.addEventListener("scroll", handleSourceScroll, { passive: true });
    previewEl.addEventListener("scroll", handlePreviewScroll, { passive: true });
    for (const eventName of ["wheel", "pointerdown", "touchstart", "focusin"]) {
      sourceEl.addEventListener(eventName, handleSourceIntent, { passive: true });
      previewEl.addEventListener(eventName, handlePreviewIntent, { passive: true });
    }
    sourceEl.addEventListener("keydown", handleSourceIntent, true);
    previewEl.addEventListener("keydown", handlePreviewIntent, true);

    syncPreviewToCaretRef.current = (caretView) => {
      claimPane("source");
      const caretLine = caretView.state.doc.lineAt(
        caretView.state.selection.main.head,
      ).number;
      scheduleSync("caret", caretLine);
    };

    const resizeObserver =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver(invalidateAnchors);
    resizeObserver?.observe(sourceEl);
    resizeObserver?.observe(view.contentDOM);
    resizeObserver?.observe(previewEl);
    const previewContent = previewEl.querySelector<HTMLElement>(".markdown-body");
    if (previewContent) {
      resizeObserver?.observe(previewContent);
    }

    function handlePreviewLoad(event: Event) {
      if (event.target instanceof HTMLImageElement) {
        invalidateAnchors();
      }
    }
    previewEl.addEventListener("load", handlePreviewLoad, true);
    previewEl.addEventListener("error", handlePreviewLoad, true);
    previewEl.addEventListener(
      MARKDOWN_GEOMETRY_CHANGE_EVENT,
      invalidateAnchors,
    );

    const fonts = document.fonts;
    void fonts?.ready.then(() => {
      if (active) {
        invalidateAnchors();
      }
    });
    fonts?.addEventListener?.("loadingdone", invalidateAnchors);
    scheduleSync("source");

    return () => {
      active = false;
      sourceEl.removeEventListener("scroll", handleSourceScroll);
      previewEl.removeEventListener("scroll", handlePreviewScroll);
      for (const eventName of ["wheel", "pointerdown", "touchstart", "focusin"]) {
        sourceEl.removeEventListener(eventName, handleSourceIntent);
        previewEl.removeEventListener(eventName, handlePreviewIntent);
      }
      sourceEl.removeEventListener("keydown", handleSourceIntent, true);
      previewEl.removeEventListener("keydown", handlePreviewIntent, true);
      previewEl.removeEventListener("load", handlePreviewLoad, true);
      previewEl.removeEventListener("error", handlePreviewLoad, true);
      previewEl.removeEventListener(
        MARKDOWN_GEOMETRY_CHANGE_EVENT,
        invalidateAnchors,
      );
      resizeObserver?.disconnect();
      fonts?.removeEventListener?.("loadingdone", invalidateAnchors);
      syncPreviewToCaretRef.current = () => {};
      if (scheduledFrame !== null) {
        cancelAnimationFrame(scheduledFrame);
      }
    };
  }, [activeEditorMode, isEditorReady, linkedScrolling]);

  useEffect(() => {
    if (!linkDialog) {
      return;
    }
    const focusTimer = window.setTimeout(() => {
      if (linkDialog.text.trim()) {
        linkUrlInputRef.current?.focus();
        return;
      }
      linkTextInputRef.current?.focus();
    }, 0);
    function handleEscape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeLinkDialog({ restoreFocus: true });
      }
    }
    document.addEventListener("keydown", handleEscape, true);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener("keydown", handleEscape, true);
    };
    // Opening chooses the initial field once. Depending on the whole dialog
    // state would steal focus on every keystroke.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isLinkDialogOpen]);

  useEffect(() => {
    if (!isLinkDialogOpen) {
      return;
    }
    const popover = linkPopoverRef.current;
    if (!popover) {
      return;
    }
    let scheduledFrame: number | null = null;
    const fitToVisualViewport = () => {
      scheduledFrame = null;
      setLinkDialog((current) => {
        if (!current) {
          return current;
        }
        const next = clampFloatingElementPosition(
          current.left,
          current.top,
          popover,
        );
        if (next.left === current.left && next.top === current.top) {
          return current;
        }
        return { ...current, ...next };
      });
    };
    const scheduleFit = () => {
      if (scheduledFrame === null) {
        scheduledFrame = window.requestAnimationFrame(fitToVisualViewport);
      }
    };
    const visualViewport = window.visualViewport;
    const resizeObserver = typeof ResizeObserver === "undefined"
      ? null
      : new ResizeObserver(scheduleFit);
    resizeObserver?.observe(popover);
    window.addEventListener("resize", scheduleFit);
    visualViewport?.addEventListener("resize", scheduleFit);
    visualViewport?.addEventListener("scroll", scheduleFit);
    scheduleFit();
    return () => {
      resizeObserver?.disconnect();
      window.removeEventListener("resize", scheduleFit);
      visualViewport?.removeEventListener("resize", scheduleFit);
      visualViewport?.removeEventListener("scroll", scheduleFit);
      if (scheduledFrame !== null) {
        window.cancelAnimationFrame(scheduledFrame);
      }
    };
  }, [isLinkDialogOpen]);

  useEffect(() => {
    if (!isCommentPreviewOpen) {
      return;
    }
    const focusTimer = window.setTimeout(() => commentNoteRef.current?.focus(), 0);
    function handleEscape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeCommentPreview({ restoreFocus: true });
      }
    }
    document.addEventListener("keydown", handleEscape, true);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener("keydown", handleEscape, true);
    };
  }, [isCommentPreviewOpen]);

  useEffect(() => {
    if (!aiInline) {
      return;
    }
    function handleEscape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeAiInlineEdit({ restoreFocus: true });
      }
    }
    document.addEventListener("keydown", handleEscape, true);
    return () => {
      document.removeEventListener("keydown", handleEscape, true);
    };
  }, [aiInline]);

  useEffect(() => {
    if (!inlineToolbar.visible && !isLinkDialogOpen && !isCommentPreviewOpen && !aiInline) {
      return;
    }
    function handleDocumentPointerDown(event: PointerEvent) {
      const target = event.target instanceof Element ? event.target : null;
      if (!target) {
        return;
      }
      if (
        target.closest(".source-pane") ||
        target.closest(".editor-inline-toolbar") ||
        target.closest(".editor-link-popover") ||
        target.closest(".editor-comment-popover") ||
        target.closest(".editor-ai-popover")
      ) {
        return;
      }
      hideInlineToolbar();
      closeLinkDialog();
      closeCommentPreview();
      closeAiInlineEdit();
    }
    function handleDocumentFocusIn(event: FocusEvent) {
      const target = event.target instanceof Element ? event.target : null;
      if (!target) {
        return;
      }
      if (
        target.closest(".source-pane") ||
        target.closest(".editor-inline-toolbar") ||
        target.closest(".editor-link-popover") ||
        target.closest(".editor-comment-popover") ||
        target.closest(".editor-ai-popover")
      ) {
        return;
      }
      hideInlineToolbar();
      closeLinkDialog();
      closeCommentPreview();
      closeAiInlineEdit();
    }
    document.addEventListener("pointerdown", handleDocumentPointerDown, true);
    document.addEventListener("focusin", handleDocumentFocusIn, true);
    return () => {
      document.removeEventListener("pointerdown", handleDocumentPointerDown, true);
      document.removeEventListener("focusin", handleDocumentFocusIn, true);
    };
  }, [aiInline, inlineToolbar.visible, isCommentPreviewOpen, isLinkDialogOpen]);

  // `page.updated_at` is the published/visible instant and does not move on
  // an in-place draft autosave (PUB-06); `draft_saved_at` is the checkpoint
  // instant for that case. Every consumer of "when was this last saved" in
  // the editor reads this derived value instead of `page.updated_at`
  // directly, so the "Saved just now" affordance and its refresh timer track
  // autosaves the same way the meta line and SyncPill do.
  const lastSavedAt = page?.draft_saved_at ?? page?.updated_at ?? null;
  // L-2 (260908 UI audit): shared with SyncPill's own "Saved just now" check
  // so the meta line and the pill agree on when the redundancy window ends.
  const savedJustNow = isRecentTimestamp(lastSavedAt, saveRelativeNow);

  useEffect(() => {
    const refreshDelay = getSavedRelativeTimeRefreshDelay(lastSavedAt, saveRelativeNow);
    if (refreshDelay === null) {
      return;
    }
    const timer = window.setTimeout(() => setSaveRelativeNow(Date.now()), refreshDelay);
    return () => window.clearTimeout(timer);
  }, [lastSavedAt, saveRelativeNow]);

  useEffect(() => {
    if (
      !isEditorReady ||
      mode !== "edit" ||
      !hasUnsavedChanges ||
      !canSave ||
      Boolean(conflict) ||
      saveError
    ) {
      clearAutoSaveTimer(autoSaveTimerRef);
      return;
    }
    // A dirty period owns one deadline. Revision changes re-run this effect so
    // edits made during an in-flight save can start their own checkpoint, but
    // an already-armed timer is never replaced, so typing cannot postpone it.
    if (autoSaveTimerRef.current === null) {
      scheduleAutosave(autoSaveTimerRef, autosaveCheckpointMs, () => {
        saveRef.current({ source: "auto" });
      });
    }
  }, [
    autosaveCheckpointMs,
    canSave,
    conflict,
    editorRevision,
    hasUnsavedChanges,
    isEditorReady,
    saveError,
    mode,
  ]);

  // Narrow the effect deps to the three fields we actually read. `useBlocker`
  // returns a fresh object identity on every render that touches relevant
  // state, so depending on the whole blocker re-fires the effect even when
  // the blocker state has not changed (FP-C3).
  useEffect(() => {
    if (navigationBlocker.state !== "blocked") {
      return;
    }
    if (window.confirm(dismissalRiskMessage)) {
      navigationConfirmedRef.current = true;
      navigationBlocker.proceed();
      return;
    }
    navigationBlocker.reset();
  // `useBlocker` returns a new wrapper object while the three members below
  // remain the behavioral contract used by this effect.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    dismissalRiskMessage,
    navigationBlocker.state,
    navigationBlocker.proceed,
    navigationBlocker.reset,
  ]);

  useEffect(() => {
    // beforeunload covers refresh, close-tab, address-bar navigation, and
    // full-page programmatic navigation. useBlocker only fires on React Router
    // navigation. DO NOT remove without an explicit replacement for these
    // paths. pagehide is registered here too so one dismissal shares one
    // latch -- a browser fires beforeunload then pagehide for the same
    // dismissal, and the backstop never updates lastSavedFingerprintRef, so
    // it cannot dedupe itself the way save() does.
    function flushDismissalAutosave() {
      // The person already chose to leave in the editor's own warning (a
      // plain link can still unload the page): leaving sends nothing.
      if (navigationConfirmedRef.current) return;
      const fingerprint = draftSaveFingerprint(
        latestDraftRef.current,
        frontmatterExtraLinesRef.current,
      );
      if (dismissalAutosaveFingerprintRef.current === fingerprint) {
        return;
      }
      if (autosaveBackstopRef.current({ allowInFlight: true })) {
        dismissalAutosaveFingerprintRef.current = fingerprint;
      }
    }
    function handleBeforeUnload(event: BeforeUnloadEvent) {
      if (!hasDismissalRisk || navigationConfirmedRef.current) {
        return;
      }
      flushDismissalAutosave();
      event.preventDefault();
      event.returnValue = "";
    }
    window.addEventListener("beforeunload", handleBeforeUnload);
    window.addEventListener("pagehide", flushDismissalAutosave);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
      window.removeEventListener("pagehide", flushDismissalAutosave);
    };
  }, [
    hasDismissalRisk,
  ]);

  useEffect(() => {
    // Handle native links after React Router has had a chance to handle the
    // click. Router links prevent the default and use the navigation blocker.
    function handleDocumentLinkClick(event: MouseEvent) {
      if (
        !hasDismissalRisk ||
        navigationConfirmedRef.current ||
        event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey
      ) {
        return;
      }
      const target = event.target instanceof Element ? event.target : null;
      const anchor = target?.closest<HTMLAnchorElement>("a[href]");
      if (!anchor || anchor.hasAttribute("download")) {
        return;
      }
      const anchorTarget =
        anchor.getAttribute("target") ||
        document.querySelector("base[target]")?.getAttribute("target") ||
        "";
      if (anchorTarget && anchorTarget !== "_self") {
        return;
      }
      const href = anchor.getAttribute("href");
      if (!href || href.startsWith("#") || href.startsWith("mailto:") || href.startsWith("tel:")) {
        return;
      }
      const url = new URL(anchor.href, window.location.href);
      if (url.origin !== window.location.origin) {
        return;
      }
      if (window.confirm(dismissalRiskMessage)) {
        navigationConfirmedRef.current = true;
        return;
      }
      event.preventDefault();
      event.stopPropagation();
    }
    document.addEventListener("click", handleDocumentLinkClick);
    return () => document.removeEventListener("click", handleDocumentLinkClick);
  }, [dismissalRiskMessage, hasDismissalRisk]);

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (shortcutHelpOpen && event.key === "Escape") {
        event.preventDefault();
        setShortcutHelpOpen(false);
        return;
      }
      if (
        event.key === "?" &&
        !event.metaKey &&
        !event.ctrlKey &&
        !event.altKey &&
        !isEditableShortcutTarget(event.target) &&
        !hasTextSelection()
      ) {
        event.preventDefault();
        setShortcutHelpOpen(true);
        return;
      }
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        saveRef.current({ source: "manual" });
        return;
      }
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "e") {
        event.preventDefault();
        setEditorMode((current) => nextEditorMode(current, singlePaneViewport));
        return;
      }
      if (
        (event.metaKey || event.ctrlKey) &&
        !event.shiftKey &&
        event.key === "\\"
      ) {
        event.preventDefault();
        if (!singlePaneViewport) {
          setEditorMode((current) => (current === "split" ? "source" : "split"));
        }
        return;
      }
      if (
        (event.metaKey || event.ctrlKey) &&
        event.shiftKey &&
        event.key.toLowerCase() === "o"
      ) {
        event.preventDefault();
        if (!isCompactEditorViewport()) {
          setFocusMode((current) => !current);
        }
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [shortcutHelpOpen, singlePaneViewport]);

  useEffect(() => {
    function flushCheckpoint() {
      saveRef.current({ source: "auto" });
    }
    function handleVisibilityChange() {
      if (document.visibilityState === "hidden") {
        flushCheckpoint();
      }
    }
    function handleCompositionStart() {
      isComposingRef.current = true;
    }
    function handleCompositionEnd() {
      isComposingRef.current = false;
      if (pendingPublishRef.current) {
        const queuedPublish = pendingPublishRef.current;
        pendingPublishRef.current = null;
        pendingAutosaveRef.current = false;
        saveRef.current(queuedPublish);
        return;
      }
      if (pendingAutosaveRef.current) {
        pendingAutosaveRef.current = false;
        flushCheckpoint();
      }
    }
    // pagehide is registered on the beforeunload effect instead (PUB-08):
    // one dismissal fires both events, and only that effect's latch can
    // dedupe them.
    document.addEventListener("visibilitychange", handleVisibilityChange);
    document.addEventListener("compositionstart", handleCompositionStart, true);
    document.addEventListener("compositionend", handleCompositionEnd, true);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      document.removeEventListener("compositionstart", handleCompositionStart, true);
      document.removeEventListener("compositionend", handleCompositionEnd, true);
    };
  }, []);

  function completeReviewEditIfNeeded(source: SaveOptions["source"]): ContextPublishNotice | null {
    if (source === "auto" || !fromReview || !reviewItemId || reviewLinkLeftRef.current ||
        reviewEditCompletedRef.current) return null;
    // Publishing approves reviews for this exact draft in the same transaction.
    reviewEditCompletedRef.current = true;
    return { kind: "review_completed" };
  }

  function publishNotice(
    warnings: { code: string; message: string }[],
    reviewNotice: ContextPublishNotice | null,
    reviewSuperseded = false,
  ): ContextPublishNotice {
    if (reviewNotice) {
      return reviewNotice;
    }
    if (reviewSuperseded) {
      return { kind: "review_superseded" };
    }
    if (warnings.some((warning) => warning.code === "published_with_findings")) {
      return { kind: "published_with_findings" };
    }
    return { kind: "published" };
  }

  function navigateToPublishedContext(
    pageId: string,
    notice: ContextPublishNotice,
    requestId: number,
  ) {
    if (!isCurrentSaveRequest(requestId, saveRequestIdRef)) return;
    if (!isEditorMountedRef.current) return;
    if (editorRevisionRef.current > acknowledgedRevisionRef.current || hasPendingUploadSlots()) {
      setStatus(
        t("editor.publishedNewerEdits", {
          defaultValue:
            "An earlier version was published. Your newer changes remain in the editor.",
        }),
      );
      return;
    }
    navigationConfirmedRef.current = true;
    navigate(contextPageHref(routeWorkspaceId, pageId), {
      replace: true,
      state: { contextPublishNotice: notice },
    });
  }

  // A queued save runs after React re-renders, so it writes the editor's text
  // as it is then; a draft passed for this render is already shown there.
  function queueSave(options: SaveOptions) {
    pendingPublishRef.current = { ...options, draft: undefined };
  }

  /** Saves the draft; resolves with the overlap when it overlapped another save. */
  async function save(options: SaveOptions = {}): Promise<ContextMergeConflict | undefined> {
    const source = options.source ?? "manual";
    // After the person chose to leave, nothing saves on its own.
    if (source === "auto" && navigationConfirmedRef.current) return;
    // The draft this save writes: a caller's (a merge resolution) or the editor's.
    const authored: DraftSnapshot = options.draft ?? {
      ...currentDraft,
      body: options.bodyOverride ?? body,
      slug: mode === "edit" ? pageSlug : normalizedSlug,
      title: title.trim(),
    };
    const submittedBody = authored.body;
    const serializedBody = serializeDraftBody(authored, frontmatterExtraLinesRef.current);
    const inputError = inputTextError(authored.title, TITLE_MAX_LENGTH) || markdownInputError(serializedBody);
    if (inputError) {
      setStatus(inputError);
      setSaveError(true);
      return;
    }
    if (options.publish && stalePublishState !== "idle") {
      return;
    }
    if (isComposingRef.current) {
      clearAutoSaveTimer(autoSaveTimerRef);
      if (source === "auto") {
        pendingAutosaveRef.current = true;
      } else {
        queueSave({ ...options, source });
      }
      return;
    }
    if (source !== "auto") {
      setTitleValidationRequested(true);
    }
    if (source === "manual" && options.publish && !options.skipFenceCheck) {
      const finding = findUnclosedCodeFence(submittedBody);
      if (finding) {
        setFencePublishPrompt({
          closingFence: finding.closingFence,
          message: t("editor.unclosedFenceMessage", {
            defaultValue: "Unclosed code fence opened at line {{line}}.",
            line: finding.line,
          }),
        });
        return;
      }
    }
    if (!canSave || (conflict && !options.resolveConflict)) {
      if (!conflict && source !== "auto" && saveBlockedReason) {
        if (missingTitle) {
          titleRef.current?.focus();
        } else {
          setStatus(saveBlockedReason);
        }
      }
      return;
    }
    if (!workspaceId) {
      return;
    }
    clearAutoSaveTimer(autoSaveTimerRef);
    if (savingRef.current) {
      // An autosave tick can be in flight when the author asks to publish.
      // Dropping the request here loses the one thing only they can decide, so
      // the intent is remembered and re-run once the current save settles.
      if (source !== "auto") {
        queueSave({ ...options, source });
      } else {
        pendingAutosaveRef.current = true;
      }
      return;
    }
    const requestId = saveRequestIdRef.current + 1;
    saveRequestIdRef.current = requestId;
    const dispatchedRevision = editorRevisionRef.current;
    const dispatchedDraft = authored;
    const dispatchedFingerprint = fingerprintOf(dispatchedDraft);
    const contentUnchanged =
      dispatchedFingerprint === lastSavedFingerprintRef.current &&
      !(source === "manual" && page?.version_status === "draft" && page.block_map_stale);
    if (
      contentUnchanged &&
      (source === "auto" || !page || publicationState === "published")
    ) {
      acknowledgeEditorRevision(dispatchedRevision);
      setSaveError(false);
      return;
    }
    const controller = new AbortController();
    savingRef.current = true;
    setIsSaving(true);
    updateInFlightRevision(dispatchedRevision);
    setSaveError(false);
    setStatus(null);
    setConflict(null);
    // Like every write response, this save's result decides where the editor
    // writes only if no later response was adopted since it was sent.
    let adoptedBefore = adoptionSeqRef.current;
    let publishRequestStarted = false;
    let targetVersionId: string | null = null;
    try {
      if (mode === "create" && !page) {
        const submittedDraft = authored;
        // An upload or reference may be creating the page already.
        const creation = createEditorPage(workspaceId, {
          title: submittedDraft.title,
          body_md: serializeDraftBody(submittedDraft, frontmatterExtraLinesRef.current),
          page_type: submittedDraft.pageType,
          tags: submittedDraft.tags,
          aliases: submittedDraft.aliases,
          placement_parent_node_id: submittedDraft.destinationNodeId || null,
        }, {
          signal: controller.signal,
        });
        const created = await creation.promise;
        if (!isCurrentSaveRequest(requestId, saveRequestIdRef)) return;
        if (!isEditorMountedRef.current) return;
        adoptEditablePage(created);
        adoptedBefore = adoptionSeqRef.current;
        setPublicationState("never-published");
        sessionVersionIdRef.current = created.version_id;
        // A page another request created holds none of this text yet.
        const createdWithText = creation.started;
        if (createdWithText) {
          acknowledgeEditorRevision(dispatchedRevision);
          markEditorContentSaved({ ...submittedDraft, title: created.title, slug: created.slug });
        }
        let savedPage = created;
        let savedDraft = submittedDraft;
        const followUpRevision = editorRevisionRef.current;
        const latestDraft = latestDraftRef.current;
        if (
          !createdWithText || (
            followUpRevision > dispatchedRevision &&
            latestDraft.slug === submittedDraft.slug &&
            latestDraft.destinationNodeId === submittedDraft.destinationNodeId
          )
        ) {
          const followUpDraft = {
            ...latestDraft,
            title: latestDraft.title.trim() || created.title,
          };
          updateInFlightRevision(followUpRevision);
          savedPage = await autosavePage(workspaceId, created.id, {
            title: followUpDraft.title,
            body_md: serializeDraftBody(
              followUpDraft,
              frontmatterExtraLinesRef.current,
            ),
            page_type: followUpDraft.pageType,
            tags: followUpDraft.tags,
            aliases: followUpDraft.aliases,
            base_version_id: created.version_id,
            base_content_hash: created.content_hash,
            expected_editing_revision: created.editing_revision,
            version_id: created.version_id,
            base_snapshot: draftBaseSnapshotOf(created),
            destination_node_id: followUpDraft.destinationNodeId || null,
            idempotency_key: newIdempotencyKey(),
            on_stale: "conflict",
            retry_only: false,
          }, { signal: controller.signal });
          if (!isCurrentSaveRequest(requestId, saveRequestIdRef)) return;
          if (!isEditorMountedRef.current) return;
          savedDraft = followUpDraft;
          acknowledgeEditorRevision(followUpRevision);
        }
        const superseded = adoptionSeqRef.current !== adoptedBefore &&
          !isNewerServerResult(savedPage.version_id, savedPage.editing_revision, adoptedBefore);
        if (!superseded) adoptEditablePage(savedPage);
        setSaveRelativeNow(Date.now());
        markEditorContentSaved({ ...savedDraft, title: savedPage.title, slug: savedPage.slug });
        setPublicationState("never-published");
        if (editorRevisionRef.current > acknowledgedRevisionRef.current) {
          return;
        }
        if (source === "auto") {
          return;
        }
        // Where the editor writes now: a later result may have chosen it.
        const writing = superseded && editablePageRef.current?.id === savedPage.id ? editablePageRef.current : savedPage;
        if (!options.publish) {
          navigationConfirmedRef.current = true;
          navigate(`${contextEditHref(workspaceId, writing.id)}?version_id=${encodeURIComponent(writing.version_id)}`, { replace: true });
          return;
        }
        if (superseded || referencesUnshown(writing)) {
          showServerReferences(writing);
          setStatus(t("editor.publishHeldShared"));
          return;
        }
        publishRequestStarted = true;
        const publishedResult = await publishEditorPage(
          workspaceId,
          savedPage.id,
          savedPage.version_id,
          {
            reason: "Published from Page editor.",
            publish_despite_findings: options.publishDespiteFindings ?? false,
            expected_content_hash: savedPage.content_hash,
            expected_references_hash: savedPage.references_hash,
            // A page created here has no review yet.
            expected_review_item_id: null,
          },
          { signal: controller.signal },
        );
        if (!isCurrentSaveRequest(requestId, saveRequestIdRef)) return;
        if (!isEditorMountedRef.current) return;
        sessionVersionIdRef.current = null;
        pageIdRef.current = publishedResult.page.id;
        setPage(publishedResult.page);
        setPublicationState("published");
        setStalePublishState("idle");
        setPublishedWarningStatus(publishedResult.warnings);
        const reviewNotice = completeReviewEditIfNeeded(source);
        navigateToPublishedContext(
          publishedResult.page.id,
          publishNotice(publishedResult.warnings, reviewNotice),
          requestId,
        );
        return;
      }

      if (!page) return;
      if (contentUnchanged) {
        acknowledgeEditorRevision(dispatchedRevision);
        if (!options.publish) {
          return;
        }
        const target = editablePageRef.current?.id === page.id ? editablePageRef.current : page;
        if (serverTextUnshown() || referencesUnshown(target)) {
          // Nothing is unsaved: show the draft as it stands, then the next
          // Publish publishes what is shown.
          showServerDraft(target);
          setStatus(t("editor.publishHeldShared"));
          return;
        }
        publishRequestStarted = true;
        const shownMerge = editorMergePreviewRef.current;
        const publishedResult = await publishEditorPage(
          workspaceId,
          page.id,
          page.version_id,
          {
            reason: "Published from Page editor.",
            publish_despite_findings: options.publishDespiteFindings ?? false,
            expected_content_hash: page.content_hash,
            expected_references_hash: page.references_hash,
            // The review shown with this draft (none: null); publishing
            // approves it, so a different one refuses the write.
            expected_review_item_id: editorOpenReviewIdRef.current,
          },
          {
            signal: controller.signal,
            shownPreview: shownMerge && shownMerge.editing_revision === page.editing_revision
              ? shownMerge
              : null,
          },
        );
        if (!isCurrentSaveRequest(requestId, saveRequestIdRef)) return;
        if (!isEditorMountedRef.current) return;
        sessionVersionIdRef.current = null;
        pageIdRef.current = publishedResult.page.id;
        setPage(publishedResult.page);
        setPublicationState("published");
        setStalePublishState("idle");
        setPublishedWarningStatus(publishedResult.warnings);
        const reviewNotice = completeReviewEditIfNeeded(source);
        navigateToPublishedContext(
          publishedResult.page.id,
          publishNotice(publishedResult.warnings, reviewNotice),
          requestId,
        );
        return;
      }
      const submittedDraft = authored;
      const saveBase = editablePageRef.current ?? page;
      const requestedSessionVersionId = sessionVersionIdRef.current;
      targetVersionId = requestedSessionVersionId ?? saveBase.version_id;
      const payload = {
        title: submittedDraft.title,
        body_md: serializeDraftBody(submittedDraft, frontmatterExtraLinesRef.current),
        page_type: submittedDraft.pageType,
        tags: submittedDraft.tags,
        aliases: submittedDraft.aliases,
        base_version_id: saveBase.version_id,
        base_content_hash: saveBase.content_hash,
        expected_editing_revision: saveBase.editing_revision,
        version_id: requestedSessionVersionId ?? saveBase.version_id,
        base_snapshot: draftBaseSnapshotRef.current ?? draftBaseSnapshotOf(saveBase),
        destination_node_id: submittedDraft.destinationNodeId || null,
        idempotency_key: newIdempotencyKey(),
        start_from_version_id: startFromFor(saveBase),
        on_stale: "conflict" as const,
        retry_only: false,
      };
      const updated = await autosavePage(workspaceId, page.id, payload, {
        signal: controller.signal,
      });
      if (!isCurrentSaveRequest(requestId, saveRequestIdRef)) return;
      if (!isEditorMountedRef.current) return;
      if (adoptionSeqRef.current !== adoptedBefore &&
          !isNewerServerResult(updated.version_id, updated.editing_revision, adoptedBefore)) {
        // An upload or reference result adopted meanwhile chose another draft
        // or a newer revision: this result changes nothing in the editor, and
        // its text is saved again where the editor writes now, on the base the
        // editor holds. That save can ask about an overlap the first save
        // already settled; this rare race is accepted rather than tracking
        // which draft holds which save.
        pendingAutosaveRef.current = true;
        if (options.publish) setStatus(t("editor.publishHeldShared"));
        return;
      }
      // The server writes where Edit continues: the named open draft, else
      // the page's latest shared draft, else one new draft. A save with
      // nothing to add returns where the page stands without a new draft.
      const startedDraft = !isFinishedVersion(updated);
      // A different version, or the same one published in place meanwhile.
      const moved = updated.version_id !== targetVersionId || updated.version_status !== saveBase.version_status;
      if (startedDraft || moved) adoptEditablePage(updated);
      if (!startedDraft && moved) setPublicationState(readPagePublicationState(updated).state);
      const placementNotice = draftPlacementNotice(updated, saveBase.version_status === "draft", moved, t);
      if (placementNotice) setStatus(placementNotice);
      else if (startedDraft && isFinishedVersion(saveBase)) setStatus(t("editor.draftStarted"));
      // Preserve the withdrawal notice if another operation superseded the review.
      const supersededReviewByEdit =
        fromReview &&
        Boolean(reviewItemId) &&
        !reviewEditCompletedRef.current &&
        (updated.superseded_review_count ?? 0) > 0;
      if (supersededReviewByEdit) {
        reviewEditCompletedRef.current = true;
      }
      acknowledgeEditorRevision(dispatchedRevision);
      if (!fromReview && (updated.superseded_review_count ?? 0) > 0) {
        setStatus(t("editor.reviewRequestWithdrawn"));
      }
      setSaveRelativeNow(Date.now());
      if (startedDraft) {
        setPublicationState((current) =>
          current === "never-published" ? "never-published" : "staged",
        );
      }
      // I7 note: the server may have normalized the body (Auto-fix on save). We
      // deliberately do NOT re-seed the editor from updated.body_md here —
      // doing so resets the cursor mid-autosave and, because the draft
      // serializer strips leading newlines, mutates the buffer even with
      // Auto-fix off (re-review findings 3/5/6). The editor keeps the authored
      // text (a consistent, non-dirty baseline) and reflects the normalized
      // body on the next load; the explicit "Format now" button is how an
      // author pulls normalization into the live buffer.
      const hasLaterInput = hasInputSince(dispatchedRevision) || hasPendingUploadSlots();
      draftBaseSnapshotRef.current = updated.autosave_merged && hasLaterInput
        ? { body_md: payload.body_md, page_metadata: {
          title: submittedDraft.title, page_type: submittedDraft.pageType,
          tags: submittedDraft.tags, aliases: submittedDraft.aliases,
          placement_parent_node_id: submittedDraft.destinationNodeId || null,
        } }
        : draftBaseSnapshotOf(updated);
      if (updated.autosave_merged && !hasLaterInput) {
        const merged = editorContentOf(serverDraftOf(updated), contextTree);
        showEditorContent(merged);
        markEditorContentSaved(merged.draft);
      } else {
        lastSavedRef.current = {
          ...submittedDraft, title: updated.title, slug: updated.slug,
          destinationNodeId: submittedDraft.destinationNodeId,
        };
        lastSavedFingerprintRef.current = dispatchedFingerprint;
      }
      if (editorRevisionRef.current > acknowledgedRevisionRef.current) {
        return;
      }
      if (source === "auto" || !startedDraft) {
        return;
      }
      if (!options.publish) {
        // A media attach can create the page before the author's first manual
        // save. In that page-first shape `page` is already populated even
        // though this component is still mounted at /context/new. Once the
        // explicit save has persisted the editor buffer, move to the durable
        // edit URL just as the ordinary create path above does.
        if (mode === "create") {
          navigationConfirmedRef.current = true;
          navigate(`${contextEditHref(workspaceId, updated.id)}?version_id=${encodeURIComponent(updated.version_id)}`, { replace: true });
        }
        return;
      }
      if ((updated.autosave_merged && !sameShownText(draftBaseSnapshotOf(updated), {
        body_md: payload.body_md,
        page_metadata: { title: submittedDraft.title, page_type: submittedDraft.pageType,
          tags: submittedDraft.tags, aliases: submittedDraft.aliases },
      })) || referencesUnshown(updated)) {
        // This save combined the editor's text with others' saved text, or
        // landed where others changed the references: the result is in the
        // editor now, and the next Publish publishes it.
        showServerReferences(updated);
        setStatus(t("editor.publishHeldShared"));
        return;
      }
      publishRequestStarted = true;
      const publishedResult = await publishEditorPage(
        workspaceId,
        updated.id,
        updated.version_id,
        {
          reason: "Published from Page editor.",
          publish_despite_findings: options.publishDespiteFindings ?? false,
          expected_content_hash: updated.content_hash,
          expected_references_hash: updated.references_hash,
          // The review the editor showed, unless this save withdrew it or
          // landed in another draft.
          expected_review_item_id: moved || (updated.superseded_review_count ?? 0) > 0
            ? null
            : editorOpenReviewIdRef.current,
        },
        { signal: controller.signal },
      );
      if (!isCurrentSaveRequest(requestId, saveRequestIdRef)) return;
      if (!isEditorMountedRef.current) return;
      sessionVersionIdRef.current = null;
      pageIdRef.current = publishedResult.page.id;
      setPage(publishedResult.page);
      setPublicationState("published");
      setStalePublishState("idle");
      let reviewNotice: ContextPublishNotice | null = null;
      if (supersededReviewByEdit) {
        setStatus(
          t("editor.reviewSupersededByEdit", {
            defaultValue:
              "Published. The review request was superseded by this edit.",
          }),
        );
      } else {
        setPublishedWarningStatus(publishedResult.warnings);
        reviewNotice = completeReviewEditIfNeeded(source);
      }
      navigateToPublishedContext(
        publishedResult.page.id,
        publishNotice(publishedResult.warnings, reviewNotice, supersededReviewByEdit),
        requestId,
      );
    } catch (exc) {
      if (isAbortError(exc)) {
        return;
      }
      if (!isCurrentSaveRequest(requestId, saveRequestIdRef)) return;
      if (!isEditorMountedRef.current) return;
      if (exc instanceof ContextMergeReferenceLimitError
        || (exc instanceof ApiError && exc.body.error_code === "reference_limit_exceeded")) {
        setStatus(mergeErrorMessage(exc, t("editor.saveFailed")));
        return;
      }
      if (
        exc instanceof ContextMergePreviewChanged ||
        (exc instanceof ApiError && exc.status === 409 && exc.body.error_code === "context_review_changed")
      ) {
        // What publishing would write is no longer what was shown: show the
        // new merge beside Publish and let the author decide again.
        setStatus(t("context:versionBar.changed"));
        setEditorMergeReload((value) => value + 1);
        const shown = editablePageRef.current ?? page;
        if (exc instanceof ApiError && shown) {
          void readPage(workspaceId, shown.id, shown.version_id).then((fresh) => {
            if (!isEditorMountedRef.current) return;
            setPage(fresh);
            setEditorReview(openReviewOf(fresh));
          }).catch(() => undefined);
        }
        setPublicationState((current) =>
          current === "never-published" ? "never-published" : "staged",
        );
        return;
      }
      if (
        exc instanceof ApiError &&
        exc.status === 403 &&
        exc.body.error_code === "rejected_by_policy" &&
        exc.body.warnings.length > 0
      ) {
        const predicted = findUnclosedCodeFence(submittedBody);
        setFencePublishPrompt({
          closingFence: predicted?.closingFence ?? "```",
          message: exc.body.warnings
            .map((warning) =>
              t(`apiWarnings.${warning.code}`, {
                ns: "shell",
                defaultValue: t("apiWarnings.lint_publish_blocked", {
                  ns: "shell",
                  defaultValue: "Not published — a formatting issue is blocking it.",
                }),
              }),
            )
            .join(" "),
        });
        setPublicationState((current) =>
          current === "never-published" ? "never-published" : "staged",
        );
        return;
      }
      if (
        exc instanceof ApiError &&
        exc.status === 409 &&
        exc.body.error_code === "stale_context_draft"
      ) {
        // The publish target is not the latest linear eligible draft (a
        // second session, or a review that forked a successor draft). This
        // is not a base-content conflict -- the body was staged fine -- so
        // it must not open the conflict banner: exc.body carries no
        // server_version_id/server_content_hash for it to compare against
        // (the "" || fallback below would open a diff-yourself dead end),
        // and freezing autosave behind Boolean(conflict) would strand a
        // publish-eligibility failure as if it were a content race.
        setPublicationState((current) =>
          current === "never-published" ? "never-published" : "staged",
        );
        setStalePublishState("blocked");
        return;
      }
      const overlap = contextMergeConflictOf(exc);
      if (overlap) {
        setConflict({ kind: "merge" });
        return overlap;
      }
      if (exc instanceof ApiError && exc.status === 409 && exc.body.error_code === "context_start_has_shared_draft") {
        // The version this editor started from has a shared draft in its slot
        // now, without this version in it: it is merged in before saving.
        const taken = {
          draftVersionId: exc.body.server_version_id ?? "",
          commitVersionId: targetVersionId || (page?.version_id ?? ""),
        };
        startSlotTakenRef.current = taken;
        setConflict({ kind: "slot", ...taken });
        return;
      }
      if (exc instanceof ApiError && exc.status === 409 && exc.body.error_code === "context_draft_closed") {
        // Someone decided against the draft: the editor keeps its text and
        // asks whether to keep the unsaved changes.
        setConflict({
          kind: "closed",
          reason: exc.body.closed_reason ?? null,
          versionId: exc.body.server_version_id || targetVersionId || (page?.version_id ?? ""),
          revision: exc.body.server_editing_revision,
          contentHash: exc.body.server_content_hash,
        });
        return;
      }
      if (exc instanceof ApiError && exc.status === 409) {
        sessionVersionIdRef.current = null;
        setConflict({ kind: "other" });
        return;
      }
      setStatus(
        options.publish
          ? publishRequestStarted
            ? t("editor.publishFailed", {
                defaultValue: "Publish failed. Your saved draft is still available.",
              })
            : t("editor.publishSaveFailed", {
                defaultValue:
                  "Could not save your latest changes, so nothing was published. Try again.",
              })
          : apiErrorMessage(
              exc,
              t("editor.saveFailed", {
                defaultValue: "Could not save changes. Try again.",
              }),
            ),
      );
      setSaveError(true);
    } finally {
      if (isCurrentSaveRequest(requestId, saveRequestIdRef)) {
        savingRef.current = false;
        if (isEditorMountedRef.current) {
          updateInFlightRevision(null);
          setIsSaving(false);
        }
      }
    }
  }

  function setPublishedWarningStatus(
    warnings: { code: string; message: string }[],
  ) {
    const warning = warnings.find((item) => item.code === "published_with_findings");
    setStatus(
      warning
        ? t(`apiWarnings.${warning.code}`, {
            ns: "shell",
            defaultValue: t("apiWarnings.published_with_findings", {
              ns: "shell",
              defaultValue: "Published, but a formatting issue was found.",
            }),
          })
        : null,
    );
  }

  function closeFenceAndPublish() {
    if (!fencePublishPrompt) {
      return;
    }
    const view = editorViewRef.current;
    const authoredBody = view?.state.doc.toString() ?? body;
    const fixedBody = appendClosingCodeFence(
      authoredBody,
      fencePublishPrompt.closingFence,
    );
    // Reading mode unmounts the editor without clearing the ref, so a stale
    // view would swallow the dispatch and leave the buffer unfixed while the
    // published body carried the closing fence. Dispatch only into a live
    // editor -- for undo history -- and otherwise set the state directly.
    if (view?.dom?.isConnected) {
      view.dispatch({
        changes: {
          from: authoredBody.length,
          insert: fixedBody.slice(authoredBody.length),
          to: authoredBody.length,
        },
      });
      view.focus();
    } else {
      updateAuthoredBody(fixedBody);
    }
    setFencePublishPrompt(null);
    void save({
      bodyOverride: fixedBody,
      publish: true,
      skipFenceCheck: true,
      source: "manual",
    });
  }

  function publishDespiteFenceFinding() {
    setFencePublishPrompt(null);
    void save({
      publish: true,
      publishDespiteFindings: true,
      skipFenceCheck: true,
      source: "manual",
    });
  }

  // A publish the author asked for while a save was in flight runs once that
  // save settles -- from an effect rather than the save's own `finally`, so it
  // starts from the committed state (the base version the first save just
  // returned, and the text typed since) instead of the closure that queued it.
  useEffect(() => {
    if (isSaving) {
      return;
    }
    const queued = pendingPublishRef.current;
    if (queued && isEditorMountedRef.current) {
      pendingPublishRef.current = null;
      pendingAutosaveRef.current = false;
      saveRef.current(queued);
      return;
    }
    if (pendingAutosaveRef.current && isEditorMountedRef.current) {
      pendingAutosaveRef.current = false;
      saveRef.current({ source: "auto" });
    }
  }, [isSaving]);

  // Refs that get re-assigned every render must NOT mutate during render —
  // StrictMode / concurrent rendering can discard a render and leave the ref
  // pointing at a closure from a phantom render. Bind in useLayoutEffect so
  // the assignment happens synchronously after commit. Review §3.1 FP-C2.
  useLayoutEffect(() => {
    saveRef.current = (options = { source: "manual" }) => save(options);
    autosaveBackstopRef.current = (options = {}) => {
      if (
        !hasUnsavedChanges ||
        !page ||
        !workspaceId ||
        !canSave ||
        conflict ||
        (!options.allowInFlight && inFlightRevisionRef.current !== null) ||
        saveError ||
        isComposingRef.current
      ) {
        return false;
      }
      const draft = latestDraftRef.current;
      const serializedBody = serializeDraftBody(draft, frontmatterExtraLinesRef.current);
      if (markdownInputError(serializedBody)) return false;
      if (!draftDiffersFromSaved(draft)) {
        return false;
      }
      const saveBase = editablePageRef.current ?? page;
      return sendPageAutosave(workspaceId, saveBase.id, {
        title: draft.title.trim(),
        body_md: serializedBody,
        page_type: draft.pageType,
        tags: draft.tags,
        aliases: draft.aliases,
        base_version_id: saveBase.version_id,
        base_content_hash: saveBase.content_hash,
        expected_editing_revision: saveBase.editing_revision,
        version_id: sessionVersionIdRef.current ?? saveBase.version_id,
        base_snapshot: draftBaseSnapshotRef.current ?? draftBaseSnapshotOf(saveBase),
        destination_node_id: draft.destinationNodeId || null,
        idempotency_key: newIdempotencyKey(),
        start_from_version_id: startFromFor(saveBase),
        on_stale: "conflict",
        retry_only: false,
      });
    };
  });

  function hasInputSince(revision: number) {
    return editorRevisionRef.current > revision;
  }

  function referencesUnshown(target: PagePayload) {
    const shown = shownReferencesHashRef.current;
    return shown !== null && (target.references_hash ?? "") !== shown;
  }

  // References others changed are shown by opening the list (focus mode
  // hides it): its count alone does not say which ones changed.
  function showServerReferences(target: PagePayload) {
    if (referencesUnshown(target)) {
      setFocusMode(false);
      setReferencesOpen(true);
    }
    shownReferencesHashRef.current = target.references_hash ?? "";
  }

  // Shows the draft the editor writes to as it stands, text and references.
  function showServerDraft(target: PagePayload) {
    const content = editorContentOf(serverDraftOf(target), contextTree);
    showEditorContent(content);
    markEditorContentSaved(content.draft);
    draftBaseSnapshotRef.current = draftBaseSnapshotOf(target);
    showServerReferences(target);
  }

  // An image being uploaded holds a place in the editor without changing its
  // text: it is unsaved work too, so server text must not replace the editor's.
  function hasPendingUploadSlots() {
    const view = editorViewRef.current;
    return Boolean(view && countEditorUploadSlots(view.state) > 0);
  }

  // Saves the editor's text while a conflict shows; if it overlaps another
  // save, asks how to combine it -- with choices that hold everything typed.
  async function saveAndCombine(): Promise<void> {
    const revision = editorRevisionRef.current;
    const overlap = await saveRef.current({ source: "manual", resolveConflict: true });
    if (!overlap) return;
    if (hasInputSince(revision)) return saveAndCombine();
    askToCombine(overlap);
  }

  // Asks how to combine an overlapping save. The chosen result becomes the
  // editor's text, based on the server draft the merge used, and the ordinary
  // save writes it; if that save overlaps again, the newer choices are asked.
  function askToCombine(overlap: ContextMergeConflict, refreshed = false) {
    const pageId = pageIdRef.current ?? page?.id;
    if (!workspaceId || !pageId) return;
    merge.resolveConflict({
      kind: "save",
      workspaceId,
      pageId,
      oursBody: serializeDraftBody(latestDraftRef.current, frontmatterExtraLinesRef.current),
      preview: overlap.merge_preview,
      refreshed,
      async apply(resolution) {
        const result = resolvedMergeResult(resolution);
        const content = editorContentOf({ ...result.page_metadata, id: pageId, slug: pageSlug, body_md: result.body_md }, contextTree);
        showEditorContent(content);
        markDraftMutation();
        rebaseOntoServerDraft(overlap);
        const next = await saveRef.current({ source: "manual", draft: content.draft, resolveConflict: true });
        if (next) askToCombine(next, true);
      },
    });
  }

  // Later saves are based on the server draft a merge was computed against.
  function rebaseOntoServerDraft(overlap: ContextMergeConflict) {
    const server = overlap.merge_preview;
    const base = editablePageRef.current;
    if (base) {
      editablePageRef.current = {
        ...base,
        version_id: server.version_id,
        // The merge was computed against the page's latest (a shared draft,
        // or the published version when no draft is open), or against the
        // finished version a separate draft starts from.
        version_status: server.version_id === server.published_version_id
          ? "published_snapshot"
          : server.version_id === base.version_id ? base.version_status : "draft",
        editing_revision: overlap.server_editing_revision,
        content_hash: server.content_hash,
      };
    }
    sessionVersionIdRef.current = server.version_id;
    draftBaseSnapshotRef.current = overlap.server_snapshot;
    // The saved state is now that server draft, whose text the editor never
    // held: nothing the editor holds counts as already saved.
    lastSavedFingerprintRef.current = null;
  }

  // "Merge changes": send the editor's current text again, so the choices
  // include everything typed since the conflict; with nothing of this
  // session's own unsaved, take the server's draft instead.
  function combineChanges() {
    if (!draftDiffersFromSaved({ ...currentDraft, slug: pageSlug, title: title.trim() })) {
      void reloadLatest();
      return;
    }
    void saveAndCombine();
  }

  // "Keep changes" after the draft was discarded or rejected: start a new
  // draft from the closed one with everything the editor holds -- the closed
  // draft's text and the changes not saved yet. What others saved to it after
  // this editor's last save is merged in; overlaps ask as usual.
  async function keepChangesAfterClose() {
    const current = editablePageRef.current ?? page;
    if (!workspaceId || !current || conflict?.kind !== "closed" || savingRef.current ||
        resolvingClosedRef.current) return;
    const closedId = conflict.versionId;
    resolvingClosedRef.current = true;
    setResolvingClosed(true);
    let taken: { draftVersionId: string; commitVersionId: string } | null = null;
    try {
      editablePageRef.current = {
        ...current, version_id: closedId, version_status: "closed",
        editing_revision: conflict.revision ?? current.editing_revision,
        content_hash: conflict.contentHash ?? current.content_hash,
      };
      sessionVersionIdRef.current = closedId;
      forkSourceRef.current = closedId;
      takeStartSlotConflict();
      setConflict(null);
      await saveAndCombine();
      taken = takeStartSlotConflict();
      const now = editablePageRef.current;
      if (!taken && now?.version_status === "draft" && now.version_id !== closedId) {
        setStatus(t("editor.restartedClosedDraft"));
      }
    } catch (error) {
      setStatus(apiErrorMessage(error, t("editor.saveFailed")));
    } finally {
      resolvingClosedRef.current = false;
      setResolvingClosed(false);
    }
    // The closed draft's slot has a shared draft now: "Keep changes" already
    // said to keep them, so they are merged into it.
    if (taken) await bringStartIntoSharedDraft(taken.draftVersionId, taken.commitVersionId, { fromConflict: true });
  }

  // Merges a finished version the person started from into its slot's shared
  // draft with the ordinary bring-in, then saves the editor's own unsaved
  // changes onto the result. The editor's text and the base it was typed on
  // stay as they are, so that save sends only this editor's changes. With
  // `preview`, the merge the person saw is written as shown (an overlap
  // through the merge dialog); "Keep changes" already said to merge, so it
  // reads the merge at once.
  async function bringStartIntoSharedDraft(draftVersionId: string, commitVersionId: string,
    { fromConflict, preview }: { fromConflict: boolean; preview?: ContextMergePreview }) {
    const pageId = pageIdRef.current ?? page?.id;
    if (!workspaceId || !pageId || !draftVersionId || !commitVersionId || resolvingClosedRef.current) return;
    const requestWorkspaceId = workspaceId;
    const generation = editorGenerationRef.current;
    const savedBase = draftBaseSnapshotRef.current;
    const hadUnsaved = draftDiffersFromSaved(latestDraftRef.current);
    resolvingClosedRef.current = true;
    setResolvingClosed(true);
    takeStartSlotConflict();
    setConflict(null);
    try {
      const adoptedBefore = adoptionSeqRef.current;
      const target = { kind: "bring_in" as const, workspaceId: requestWorkspaceId, pageId };
      const write = (choice: PreparedMergeChoice) => bringInPageVersion(requestWorkspaceId, pageId, draftVersionId, choice);
      const merged = await (preview
        ? merge.runMergeWrite({ ...target, preview, write })
        : merge.runMergeWrite({
          ...target,
          loadPreview: () => previewPageMerge(requestWorkspaceId, pageId, draftVersionId, { commitVersionId, purpose: "bring_in" }),
          write,
        }));
      if (!isEditorMountedRef.current || workspaceIdRef.current !== requestWorkspaceId ||
          editorGenerationRef.current !== generation || pageIdRef.current !== pageId) return;
      forkSourceRef.current = undefined;
      setStartOffer(null);
      // A save that landed after the merge already holds it.
      if (!isNewerServerResult(merged.version_id, merged.editing_revision, adoptedBefore)) {
        setStatus(t("editor.startMerged"));
        return;
      }
      adoptEditablePage(merged);
      setPublicationState(readPagePublicationState(merged).state);
      // Text typed while the merge was pending is unsaved too. Pending images
      // alone keep the editor's base: their insertion saves, or removing the
      // last one shows the merged text.
      const unsavedText = hadUnsaved || draftDiffersFromSaved(latestDraftRef.current);
      if (unsavedText || hasPendingUploadSlots()) {
        if (savedBase) draftBaseSnapshotRef.current = savedBase;
        if (unsavedText) {
          lastSavedFingerprintRef.current = null;
          await saveAndCombine();
        }
      } else {
        const content = editorContentOf(serverDraftOf(merged), contextTree);
        showEditorContent(content);
        markEditorContentSaved(content.draft);
      }
      setStatus(t("editor.startMerged"));
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "AbortError")) {
        setStatus(mergeErrorMessage(error, t("editor.saveFailed")));
      }
      // Nothing was merged: the question stays, with the merge read again.
      if (fromConflict) setConflict({ kind: "slot", draftVersionId, commitVersionId });
      setStartMergeReload((value) => value + 1);
    } finally {
      resolvingClosedRef.current = false;
      setResolvingClosed(false);
    }
  }

  // "Discard changes" after a closed draft: load what Edit opens now.
  async function discardChangesAfterClose() {
    if (resolvingClosedRef.current) return;
    resolvingClosedRef.current = true;
    setResolvingClosed(true);
    try {
      await reloadLatest();
    } finally {
      resolvingClosedRef.current = false;
      setResolvingClosed(false);
    }
  }

  // `keepInputSince`: give up, leaving the editor as it is, when the person
  // typed after that revision (the reload would replace their text).
  async function reloadLatest(options: { keepInputSince?: number } = {}): Promise<boolean> {
    if (!workspaceId) return false;
    const requestWorkspaceId = workspaceId;
    const requestPageId = pageIdRef.current ?? page?.id ?? "";
    const requestEditorGeneration = editorGenerationRef.current;
    if (!requestPageId) return false;
    const isCurrentReload = () =>
      isEditorMountedRef.current &&
      workspaceIdRef.current === requestWorkspaceId &&
      pageIdRef.current === requestPageId &&
      editorGenerationRef.current === requestEditorGeneration;
    try {
      // The open draft again, or what Edit opens once it ended.
      const latest = (await readEditablePage(requestWorkspaceId, requestPageId, { versionId: page?.version_id })).page;
      if (!isCurrentReload()) return false;
      if (!latest) return false;
      if (options.keepInputSince !== undefined &&
          (hasInputSince(options.keepInputSince) || hasPendingUploadSlots())) return false;
      const restoredPublication = readPagePublicationState(latest);
      const content = editorContentOf(serverDraftOf(latest), contextTree);
      // Reload replaces the editing baseline even if the published ID is the same.
      adoptEditablePage(latest);
      shownReferencesHashRef.current = latest.references_hash ?? "";
      setEditorReview(openReviewOf(latest));
      sessionVersionIdRef.current = restoredPublication.sessionVersionId;
      setPublicationState(restoredPublication.state);
      showEditorContent(content);
      markEditorContentSaved(content.draft);
      setConflict(null);
      setStalePublishState("idle");
      acknowledgeCurrentEditorRevision();
      setSaveError(false);
      setTitleValidationRequested(false);
      return true;
    } catch (exc) {
      if (!isCurrentReload()) return false;
      if (exc instanceof PageEditingUnavailableError) {
        sessionVersionIdRef.current = null;
        setPage(null);
        setPageLoadState("read_only");
        setStatus(null);
        return false;
      }
      setStatus(apiErrorMessage(
        exc,
        t("editor.reloadLatestFailed", {
          defaultValue: "Could not reload the latest server version.",
        }),
      ));
      return false;
    }
  }

  async function reloadAfterStalePublish() {
    if (stalePublishState === "reloading") {
      return;
    }
    setStalePublishState("reloading");
    try {
      const reloaded = await reloadLatest();
      if (!reloaded) {
        setStalePublishState("error");
      }
    } catch {
      setStalePublishState("error");
    }
  }

  function updateTitle(nextTitle: string) {
    const normalizedTitle = normalizeTitleInput(nextTitle);
    if (normalizedTitle === title) {
      return;
    }
    setTitle(normalizedTitle);
    if (mode === "create" && !slugTouchedRef.current && !savingRef.current && !hasPersistedPage) {
      setPageSlug(slugify(normalizedTitle));
    }
    markDraftMutation();
  }

  function handleTitleKeyDown(event: ReactKeyboardEvent<HTMLTextAreaElement>) {
    if (event.nativeEvent.isComposing) {
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      editorViewRef.current?.focus();
    }
  }

  function resetPageMetadata(tags: string[]) {
    frontmatterExtraLinesRef.current = [];
    setPageIcon(DEFAULT_PAGE_METADATA.icon);
    setPageType(DEFAULT_PAGE_METADATA.type);
    setTagInput(tags);
    setAliasInput([]);
    setTagQuery("");
    setTagSuggestions([]);
  }

  function fingerprintOf(draft: DraftSnapshot) {
    return draftSaveFingerprint(draft, frontmatterExtraLinesRef.current);
  }

  function draftDiffersFromSaved(draft: DraftSnapshot) {
    return fingerprintOf(draft) !== lastSavedFingerprintRef.current;
  }

  function updatePageType(nextType: PageType) {
    if (nextType === pageType) return;
    setPageType(nextType);
    markDraftMutation();
  }

  function updateSlug(nextSlug: string) {
    slugTouchedRef.current = true;
    const normalizedSlugInput = normalizeSlugInput(nextSlug);
    if (normalizedSlugInput === pageSlug) {
      return;
    }
    setPageSlug(normalizedSlugInput);
    markDraftMutation();
  }

  function updateTags(nextTags: string[]) {
    setTagInput(nextTags);
    markDraftMutation();
  }

  function updateAliases(nextAliases: string[]) {
    setAliasInput(nextAliases);
    setAliasItemError(null);
    markDraftMutation();
  }

  function resizeSplitFromPointer(clientX: number, clientY: number) {
    const bounds = editorGridRef.current?.getBoundingClientRect();
    const separatorBounds = splitSeparatorRef.current?.getBoundingClientRect();
    if (!bounds || !separatorBounds) return;
    const separatorSize = stackedSplitViewport
      ? separatorBounds.height
      : separatorBounds.width;
    const totalSize = stackedSplitViewport ? bounds.height : bounds.width;
    const availableSize = Math.max(1, totalSize - separatorSize);
    const pointerOffset = stackedSplitViewport
      ? clientY - bounds.top - separatorSize / 2
      : clientX - bounds.left - separatorSize / 2;
    const percent = (pointerOffset / availableSize) * 100;
    setSplitPercent(clampSplitPercent(percent));
  }

  function handleSplitSeparatorKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    const decrease = stackedSplitViewport
      ? event.key === "ArrowUp"
      : event.key === "ArrowLeft";
    const increase = stackedSplitViewport
      ? event.key === "ArrowDown"
      : event.key === "ArrowRight";
    if (!decrease && !increase && event.key !== "Home" && event.key !== "End") return;
    event.preventDefault();
    const step = event.shiftKey ? 10 : 2;
    setSplitPercent((current) => {
      if (event.key === "Home") return 40;
      if (event.key === "End") return 60;
      return clampSplitPercent(current + (increase ? step : -step));
    });
  }

  function finishSplitPointer(event: ReactPointerEvent<HTMLDivElement>) {
    if (splitPointerIdRef.current !== event.pointerId) return;
    splitPointerIdRef.current = null;
    if (
      typeof event.currentTarget.hasPointerCapture === "function" &&
      event.currentTarget.hasPointerCapture(event.pointerId)
    ) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  }

  function updateDestination(nextDestinationNodeId: string) {
    if (nextDestinationNodeId === destinationNodeId) {
      return;
    }
    setDestinationNodeId(nextDestinationNodeId);
    markDraftMutation();
  }

  function closeEditor() {
    if ((hasUnsavedChanges || hasPendingImageUpload) &&
        !window.confirm(dismissalRiskMessage)) {
      return;
    }
    navigationConfirmedRef.current = true;
    // Back to the review, unless the editor is the tab's first page.
    if (fromReview && (window.history.state?.idx ?? 0) > 0) {
      navigate(-1);
      return;
    }
    const contextTarget = contextActiveNodeId ?? page?.id ?? null;
    navigate(contextTarget ? contextPageHref(routeWorkspaceId, contextTarget) : workspacePath(routeWorkspaceId, "context"));
  }

  function selectContextTreeNode(node: TreeNodePayload) {
    if (node.target_kind !== "context_page" || !node.slug || !node.target_id) {
      return;
    }
    setContextRailOpen(false);
    navigate(contextEditHref(routeWorkspaceId, node.target_id));
  }

  async function refreshContextTree() {
    if (!workspaceId) {
      return;
    }
    try {
      const nextTree = await listTree(workspaceId, "context");
      const knownNodeIds = new Set(nextTree.map((node) => node.id));
      setContextTree(nextTree);
      setContextExpandedNodeIds((current) => {
        const preserved = current.filter((nodeId) => knownNodeIds.has(nodeId));
        return preserved;
      });
    } catch (exc) {
      setStatus(
        apiErrorMessage(
          exc,
          t("editor.refreshContextTreeFailed", {
            defaultValue: "Failed to refresh Context tree",
          }),
        ),
      );
    }
  }

  function handleModeTabKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (
      event.key !== "ArrowRight" &&
      event.key !== "ArrowLeft" &&
      event.key !== "Home" &&
      event.key !== "End"
    ) {
      return;
    }
    event.preventDefault();
    const availableModes = singlePaneViewport
      ? EDITOR_MODES.slice(0, 2)
      : EDITOR_MODES;
    const currentIndex = Math.max(0, availableModes.indexOf(activeEditorMode));
    const nextMode = event.key === "Home"
      ? availableModes[0]
      : event.key === "End"
        ? availableModes[availableModes.length - 1]
        : availableModes[
            (
              currentIndex +
              (event.key === "ArrowLeft" ? -1 : 1) +
              availableModes.length
            ) % availableModes.length
          ];
    setEditorMode(nextMode);
    event.currentTarget
      .querySelector<HTMLButtonElement>(`#page-editor-${nextMode}-tab`)
      ?.focus();
  }

  function executeEditorCommand(
    commandId: EditorCommandId,
    commandView: EditorViewType | null = editorViewRef.current,
    options: ExecuteEditorCommandOptions = {},
  ) {
    const command = editorCommandById(commandId);
    const view = commandView ?? editorViewRef.current;
    if (!command || !view || isComposingRef.current) return false;
    if (!command.modes.includes(activeEditorMode)) return false;

    if (isTextMutationCommand(command)) {
      const selection = view.state.selection.main;
      const plan = planEditorCommand({
        body: view.state.doc.toString(),
        commandId: command.mutation,
        replaceRange: options.replaceRange,
        selection: { anchor: selection.anchor, head: selection.head },
      });
      view.dispatch({
        changes: plan.change,
        selection: plan.selection,
        scrollIntoView: true,
      });
      closeBlockMenu();
      scheduleInlineToolbarSync(view);
      view.focus();
      return true;
    }

    if (command.kind === "modal-mutation") {
      if (command.modal === "reference-picker") {
        const selection = options.replaceRange ?? view.state.selection.main;
        referenceRangeRef.current = { from: selection.from, to: selection.to };
        setReferenceQuery("");
        closeBlockMenu();
        openReferencePicker("inline");
        return true;
      }
      if (command.modal === "link-dialog") {
        return openLinkDialog(view, options.replaceRange);
      }
      const range = options.replaceRange ?? blockInsertRangeForSelection(view);
      if (command.modal === "emoji-picker") {
        const position = floatingPositionForRange(view, range);
        setEmojiPicker({
          insertPrefix: options.replaceRange ? "" : blockInsertPrefix(view, range),
          range,
          left: position.left,
          top: position.top,
        });
        closeBlockMenu();
        view.focus();
        return true;
      }
      openBlockMenu({
        query: command.modal === "math-dialog" ? "math" : "table",
        trigger: "manual",
        range,
      });
      return true;
    }

    if (command.kind === "async-attachment") {
      if (mediaUploadCapabilityState !== "ready") {
        setStatus(t("editor.imageUploadCapabilitiesUnavailable", {
          defaultValue: "Current media upload limits are unavailable. Try again after they load.",
        }));
        return true;
      }
      const range = options.replaceRange ?? blockInsertRangeForSelection(view);
      pendingImageInsertRef.current = {
        insertPrefix: options.replaceRange ? "" : blockInsertPrefix(view, range),
        range,
      };
      closeBlockMenu();
      imageFileInputRef.current?.click();
      view.focus();
      return true;
    }

    if (command.effect === "undo") return undo(view);
    if (command.effect === "redo") return redo(view);
    return openCommentPreview(view);
  }

  function scheduleInlineToolbarSync(view: EditorViewType) {
    queueMicrotask(() => {
      if (editorViewRef.current === view) {
        syncInlineToolbar(view);
      }
    });
  }

  function openLinkDialog(
    view = editorViewRef.current,
    replacementRange?: { from: number; to: number } | null,
  ) {
    if (!view) {
      return false;
    }
    const selection = replacementRange ?? view.state.selection.main;
    const selectedText = replacementRange
      ? ""
      : view.state.doc.sliceString(selection.from, selection.to);
    const selectionBox = view.coordsAtPos(selection.from);
    const viewport = visualViewportBounds();
    const minLeft = viewport.left + INLINE_TOOLBAR_MARGIN;
    const minTop = viewport.top + INLINE_TOOLBAR_MARGIN;
    const maxLeft = Math.max(
      minLeft,
      viewport.right - LINK_POPOVER_ESTIMATED_WIDTH - INLINE_TOOLBAR_MARGIN,
    );
    const maxTop = Math.max(
      minTop,
      viewport.bottom - LINK_POPOVER_ESTIMATED_HEIGHT - INLINE_TOOLBAR_MARGIN,
    );
    setLinkDialog({
      from: selection.from,
      to: selection.to,
      text: selectedText,
      url: "",
      left: clamp(selectionBox?.left ?? minLeft, minLeft, maxLeft),
      top: clamp(
        (selectionBox?.bottom ?? minTop) + INLINE_TOOLBAR_MARGIN,
        minTop,
        maxTop,
      ),
    });
    hideInlineToolbar();
    closeBlockMenu();
    closeEmojiPicker();
    closeCommentPreview();
    closeAiInlineEdit();
    view.focus();
    return true;
  }

  function closeLinkDialog(options: CloseAiInlineOptions = {}) {
    setLinkDialog(null);
    if (options.restoreFocus) {
      window.setTimeout(() => editorViewRef.current?.focus(), 0);
    }
  }

  function updateLinkDialog(patch: Partial<Pick<LinkDialogState, "text" | "url">>) {
    setLinkDialog((current) => current ? { ...current, ...patch } : current);
  }

  function insertLink(event: ReactFormEvent) {
    event.preventDefault();
    const view = editorViewRef.current;
    if (!view || !linkDialog) {
      return;
    }
    const text = linkDialog.text.trim() || "link";
    const url = normalizeLinkDestination(linkDialog.url);
    if (!url) {
      return;
    }
    const linkMarkdown = `[${escapeLinkText(text)}](${url})`;
    view.dispatch({
      changes: { from: linkDialog.from, to: linkDialog.to, insert: linkMarkdown },
      selection: { anchor: linkDialog.from + linkMarkdown.length },
      scrollIntoView: true,
    });
    closeLinkDialog({ restoreFocus: true });
  }

  function insertReference(reference: ReferenceView | ReferenceChoice) {
    const view = editorViewRef.current;
    if (!view || !workspaceId) return;
    if (activeEditorMode === "reading") setEditorMode("source");
    const href = "href" in reference ? reference.href : referenceHref(workspaceId, reference);
    if (!href) return;
    const range = referenceRangeRef.current ?? view.state.selection.main;
    const token = `@cite{${href}}`;
    view.dispatch({ changes: { from: range.from, to: range.to, insert: token }, selection: { anchor: range.from + token.length }, scrollIntoView: true });
    referenceRangeRef.current = null;
    setReferencePickerMode(null);
    if (!("href" in reference)) {
      const cached: ReferenceView = { ...reference, number: 0, href, state: "available", inline_count: 0, metadata_present: false, occurrences: [] };
      const scope = referenceCacheScopeRef.current;
      setInlineReferenceCache((current) => ({ scope, entries: [...(current.scope === scope ? current.entries : []).filter((item) => referenceKey(item) !== referenceKey(cached)), cached] }));
    }
    view.focus();
  }

  function openReferencePicker(mode: "metadata" | "inline") {
    referencePickerScopeRef.current = referenceCacheScopeRef.current;
    setReferencePickerMode(mode);
  }

  function convertSelectedReference() {
    const view = editorViewRef.current;
    if (!view || !workspaceId) return;
    const selection = view.state.selection.main;
    const source = view.state.doc.toString();
    const link = selectedDocumentLink(source, selection.from, selection.to);
    if (!link) { setStatus(t("references.selectLink")); return; }
    const confirmed = previewLinkTargets?.find((item) => item.locator === link.href);
    const href = confirmed?.href ?? link.href;
    if (!referenceTarget(href, workspaceId)) { setStatus(t("references.selectLink")); return; }
    const token = `${link.label} @cite{${href}}`;
    view.dispatch({ changes: { from: link.from, to: link.to, insert: token }, selection: { anchor: link.from + token.length }, scrollIntoView: true });
    view.focus();
  }

  async function requestReview() {
    if (!workspaceId || !page || !canRequestReview || savingRef.current) return;
    const editorScope = referenceCommandScopeRef.current;
    const owner = { scope: editorScope };
    referenceCommandOwnerRef.current = owner;
    savingRef.current = true;
    setIsSaving(true);
    setStatus(null);
    const isCurrent = () => isEditorMountedRef.current && referenceCommandOwnerRef.current === owner && referenceCommandScopeRef.current === editorScope;
    const startRevision = editorRevisionRef.current;
    try {
      // Review is requested only from the open draft the editor shows.
      const draft = editablePageRef.current?.id === page.id ? editablePageRef.current : page;
      const scope = JSON.stringify([editorScope, draft.version_id, draft.editing_revision]);
      if (reviewSubmissionRef.current?.scope !== scope) {
        reviewSubmissionRef.current = { scope, key: newIdempotencyKey() };
      }
      const submitted = await submitPageForReview(workspaceId, draft.id, {
        version_id: draft.version_id,
        expected_editing_revision: draft.editing_revision ?? 1,
        idempotency_key: reviewSubmissionRef.current.key,
        reason: "Requested review from Page editor.",
        retry_only: false,
      });
      if (!isCurrent()) return;
      reviewSubmissionRef.current = null;
      adoptEditablePage(submitted);
      if (submitted.review_item_id) {
        setEditorReview({ versionId: submitted.version_id, reviewId: submitted.review_item_id });
      }
      setStatus(t("editor.reviewRequested"));
    } catch (cause) {
      if (!isCurrent()) return;
      const draftChanged = cause instanceof ApiError && cause.status === 409 &&
        (cause.body.error_code === "editing_revision_conflict" || cause.body.error_code === "context_draft_closed");
      // The draft moved on or ended meanwhile: read it again, unless the
      // person typed since asking, so their text stays as it is.
      if (draftChanged && !hasInputSince(startRevision) && await reloadLatest({ keepInputSince: startRevision })) {
        if (isCurrent()) setStatus(t("editor.reviewRequestReloaded"));
        return;
      }
      setStatus(apiErrorMessage(cause, t("editor.reviewRequestFailed")));
    } finally {
      if (referenceCommandOwnerRef.current === owner) {
        referenceCommandOwnerRef.current = null;
        savingRef.current = false;
        if (isEditorMountedRef.current) setIsSaving(false);
      }
    }
  }

  async function mutateReferences(target: ReferenceRemoval, operation: "add" | "remove") {
    if (!workspaceId || savingRef.current || referenceBusy) return;
    const owner = { scope: referenceCommandScopeRef.current };
    referenceCommandOwnerRef.current = owner;
    const isCurrent = () => referenceCommandOwnerRef.current === owner && referenceCommandScopeRef.current === owner.scope && isEditorMountedRef.current;
    const dispatchedRevision = editorRevisionRef.current;
    const snapshot = { ...latestDraftRef.current };
    savingRef.current = true;
    setIsSaving(true);
    setReferenceBusy(true);
    setStatus(null);
    let base: PagePayload | null = null;
    try {
      const pending = pendingReferenceCommandRef.current?.scope === owner.scope ? pendingReferenceCommandRef.current : null;
      base = pending?.page ?? (page && editablePageRef.current?.id === page.id ? editablePageRef.current : page);
      if (!base && pageCreationPromiseRef.current) base = await pageCreationPromiseRef.current;
      if (!isCurrent()) return;
      if (!base) {
        // A page that does not exist yet starts with the editor's text.
        base = await createEditorPage(workspaceId, {
          title: snapshot.title.trim() || undefined,
          body_md: serializeDraftBody(snapshot, frontmatterExtraLinesRef.current),
          page_type: snapshot.pageType, tags: snapshot.tags, aliases: snapshot.aliases,
          placement_parent_node_id: snapshot.destinationNodeId || null,
        }).promise;
        if (!isCurrent()) return;
        adoptEditablePage(base);
        setPageSlug(base.slug);
        acknowledgeEditorRevision(dispatchedRevision);
        lastSavedRef.current = { ...snapshot, title: base.title, slug: base.slug };
        lastSavedFingerprintRef.current = draftSaveFingerprint(snapshot, frontmatterExtraLinesRef.current);
        setPublicationState("never-published");
      }
      // The command names the version the editor shows; the server writes to
      // the draft the slot rules choose and returns it.
      const request = pending?.request ?? {
        version_id: base.version_id, expected_editing_revision: base.editing_revision ?? 1,
        start_from_version_id: startFromFor(base),
        idempotency_key: newIdempotencyKey(),
        add: operation === "add" && "target_kind" in target ? [{ target_kind: target.target_kind, target_id: target.target_id, note: target.note ?? null }] : [],
        remove: operation === "remove" ? [target] : [],
      };
      pendingReferenceCommandRef.current = { scope: owner.scope, page: base, request, target, operation };
      const adoptedBefore = adoptionSeqRef.current;
      const changed = await changePageReferences(workspaceId, base.id, request);
      if (!isCurrent()) return;
      pendingReferenceCommandRef.current = null;
      setReferenceRetryAvailable(false);
      // Even an unchanged result names the draft the editor continues and
      // its references.
      await adoptReferenceResult(base, changed, dispatchedRevision, adoptedBefore, isCurrent);
      if (!isCurrent()) return;
      setReferencePickerMode(null);
      const referenceStatus = t(operation === "add" ? "references.added" : "references.removed");
      const placement = changed.draft_placement?.outcome === "joined" && changed.version_id !== base.version_id
        ? changed.draft_placement.version_no != null
          ? t("editor.savedToLatestDraft", { version: changed.draft_placement.version_no })
          : t("editor.savedToLatestDraftUnnumbered")
        : null;
      setStatus(placement ? `${referenceStatus} ${placement}` : referenceStatus);
    } catch (cause) {
      if (isCurrent()) {
        if (cause instanceof ApiError && cause.status >= 400 && cause.status < 500) pendingReferenceCommandRef.current = null;
        setReferenceRetryAvailable(Boolean(pendingReferenceCommandRef.current));
        if (pendingReferenceCommandRef.current) setReferencePickerMode(null);
        setStatus(apiErrorMessage(cause, t("references.saveFailed")));
        if (base && cause instanceof ApiError && cause.status === 409) await rereadAfterReferenceConflict(base, cause, isCurrent);
      }
    } finally {
      if (referenceCommandOwnerRef.current === owner) {
        referenceCommandOwnerRef.current = null;
        savingRef.current = false;
        if (isEditorMountedRef.current) {
          setIsSaving(false);
          setReferenceBusy(false);
        }
      }
    }
  }

  // Takes the draft a reference command wrote to. The editor's text and the
  // base it was typed on stay as they are, so the next save sends only this
  // editor's own changes; with nothing unsaved, the draft's text is shown.
  async function adoptReferenceResult(base: PagePayload, changed: Awaited<ReturnType<typeof changePageReferences>>,
    dispatchedRevision: number, adoptedBefore: number, isCurrent: () => boolean) {
    const keptBase = draftBaseSnapshotRef.current;
    const moved = changed.version_id !== base.version_id;
    if (!moved && changed.references) {
      if (!isNewerServerResult(changed.version_id, changed.editing_revision, adoptedBefore)) return;
      adoptEditablePage({ ...base, editing_revision: changed.editing_revision,
        references_hash: changed.references_hash, references: changed.references });
      if (keptBase) draftBaseSnapshotRef.current = keptBase;
      setPublicationState(base.current_published_version_id ? "staged" : "never-published");
    } else {
      await adoptWrittenDraft(changed.page_id, changed.version_id, isCurrent, adoptedBefore, dispatchedRevision);
    }
    // The person's own command shows the list it changed.
    if (editablePageRef.current?.version_id === changed.version_id) {
      shownReferencesHashRef.current = editablePageRef.current.references_hash ?? "";
    }
  }

  // A response decides where the editor writes only if nothing later was
  // adopted since its request: the same draft only at a newer revision,
  // another draft only when no other response was adopted meanwhile.
  function isNewerServerResult(versionId: string, revision: number | null | undefined, adoptedBefore: number) {
    const current = editablePageRef.current;
    if (current?.version_id === versionId) return (revision ?? 0) > (current.editing_revision ?? 0);
    return adoptionSeqRef.current === adoptedBefore;
  }

  // Takes the draft a reference command or an upload wrote to. The editor's
  // text and the base it was typed on stay, so the next save sends only this
  // editor's own changes; with nothing unsaved, the draft's text is shown.
  async function adoptWrittenDraft(pageId: string, versionId: string, isCurrent: () => boolean,
    adoptedBefore: number, dispatchedRevision?: number) {
    const written = await readPage(workspaceIdRef.current ?? "", pageId, versionId);
    if (!isCurrent() || !isNewerServerResult(written.version_id, written.editing_revision, adoptedBefore)) return;
    const keptBase = draftBaseSnapshotRef.current;
    adoptEditablePage(written);
    const unsaved = (dispatchedRevision !== undefined && hasInputSince(dispatchedRevision)) ||
      draftDiffersFromSaved(latestDraftRef.current) || hasPendingUploadSlots();
    if (!unsaved) {
      const content = editorContentOf(serverDraftOf(written), contextTree);
      showEditorContent(content);
      markEditorContentSaved(content.draft);
    } else if (keptBase) {
      draftBaseSnapshotRef.current = keptBase;
    }
    setPublicationState(readPagePublicationState(written).state);
  }
  adoptWrittenDraftRef.current = adoptWrittenDraft;

  // A reference command refused for a stale or ended draft takes the draft
  // Edit continues now (revision and references), keeping the editor's text
  // and its base; the person adds or removes again.
  async function rereadAfterReferenceConflict(base: PagePayload, cause: ApiError, isCurrent: () => boolean) {
    if (cause.body.error_code === "context_start_has_shared_draft") {
      const taken = { draftVersionId: cause.body.server_version_id ?? "", commitVersionId: base.version_id };
      setConflict({ kind: "slot", ...taken });
      return;
    }
    // The draft was discarded or rejected: the same question a save asks.
    if (cause.body.error_code === "context_draft_closed") {
      setConflict({ kind: "closed", reason: cause.body.closed_reason ?? null, versionId: base.version_id,
        revision: cause.body.server_editing_revision, contentHash: cause.body.server_content_hash });
      return;
    }
    const keptBase = draftBaseSnapshotRef.current;
    try {
      const entry = await readEditablePage(workspaceIdRef.current ?? "", base.id, { versionId: base.version_id });
      if (!isCurrent()) return;
      adoptEditablePage(entry.page);
      if (keptBase) draftBaseSnapshotRef.current = keptBase;
      shownReferencesHashRef.current = entry.page.references_hash ?? "";
      setPublicationState(readPagePublicationState(entry.page).state);
    } catch {
      // The refusal message stays; the next command reads again.
    }
  }

  async function reconcileReferenceCommand() {
    const pending = pendingReferenceCommandRef.current;
    if (!pending || !workspaceId || savingRef.current || referenceBusy) return;
    const owner = { scope: referenceCommandScopeRef.current };
    referenceCommandOwnerRef.current = owner;
    const isCurrent = () => referenceCommandOwnerRef.current === owner && referenceCommandScopeRef.current === owner.scope && isEditorMountedRef.current;
    savingRef.current = true;
    setIsSaving(true);
    setReferenceBusy(true);
    try {
      const refreshed = await readPage(workspaceId, pending.page.id, pending.page.version_id);
      if (!isCurrent()) return;
      // Reconcile concurrency metadata only. Writing done after the failed
      // request remains in CodeMirror and retains its unacknowledged revision.
      // The editor's text stays based on what it saved: the refreshed
      // version can hold others' text it does not show.
      const keptBase = draftBaseSnapshotRef.current;
      adoptEditablePage(refreshed);
      if (keptBase) draftBaseSnapshotRef.current = keptBase;
      pendingReferenceCommandRef.current = null;
      setReferenceRetryAvailable(false);
      setStatus(t("references.reconciled"));
    } catch {
      if (isCurrent()) setStatus(t("references.reconcileFailed"));
    } finally {
      if (referenceCommandOwnerRef.current === owner) {
        referenceCommandOwnerRef.current = null;
        savingRef.current = false;
        if (isEditorMountedRef.current) { setIsSaving(false); setReferenceBusy(false); }
      }
    }
  }

  function openCommentPreview(view = editorViewRef.current) {
    if (!view) {
      return false;
    }
    const selection = view.state.selection.main;
    if (selection.empty) {
      setStatus(
        t("editor.commentSelectText", {
          defaultValue: "Select text before adding a comment.",
        }),
      );
      return false;
    }
    const selectedText = view.state.doc.sliceString(selection.from, selection.to);
    const selectionBox = view.coordsAtPos(selection.from);
    const viewportWidth = window.innerWidth || document.documentElement.clientWidth;
    const viewportHeight = window.innerHeight || document.documentElement.clientHeight;
    const maxLeft = Math.max(
      INLINE_TOOLBAR_MARGIN,
      viewportWidth - COMMENT_POPOVER_ESTIMATED_WIDTH - INLINE_TOOLBAR_MARGIN,
    );
    const maxTop = Math.max(
      INLINE_TOOLBAR_MARGIN,
      viewportHeight - COMMENT_POPOVER_ESTIMATED_HEIGHT - INLINE_TOOLBAR_MARGIN,
    );
    setCommentPreview({
      from: selection.from,
      to: selection.to,
      selectedText,
      note: "",
      left: clamp(selectionBox?.left ?? INLINE_TOOLBAR_MARGIN, INLINE_TOOLBAR_MARGIN, maxLeft),
      top: clamp(
        (selectionBox?.bottom ?? INLINE_TOOLBAR_MARGIN) + INLINE_TOOLBAR_MARGIN,
        INLINE_TOOLBAR_MARGIN,
        maxTop,
      ),
    });
    hideInlineToolbar();
    closeBlockMenu();
    closeEmojiPicker();
    closeLinkDialog();
    closeAiInlineEdit();
    view.focus();
    return true;
  }

  function closeCommentPreview(options: CloseAiInlineOptions = {}) {
    setCommentPreview(null);
    setCommentSubmitting(false);
    if (options.restoreFocus) {
      window.setTimeout(() => editorViewRef.current?.focus(), 0);
    }
  }

  function updateCommentNote(note: string) {
    setCommentPreview((current) => current ? { ...current, note } : current);
  }

  async function createInlineComment() {
    if (!commentPreview || commentSubmitting) {
      return;
    }
    if (!page || !workspaceId) {
      setStatus(
        t("editor.commentSavePageFirst", {
          defaultValue: "Save this page before adding comments.",
        }),
      );
      return;
    }
    if (hasUnsavedChanges) {
      setStatus(
        t("editor.commentSaveEditsFirst", {
          defaultValue: "Save current edits before adding a comment.",
        }),
      );
      return;
    }
    const note = commentPreview.note.trim();
    const noteError = inputTextError(note, 5000, false);
    if (noteError) {
      setStatus(noteError);
      return;
    }
    if (!note) {
      setStatus(
        t("editor.commentNoteRequired", {
          defaultValue: "Write a comment note before creating it.",
        }),
      );
      return;
    }
    setCommentSubmitting(true);
    setStatus(null);
    try {
      const doc = editorViewRef.current?.state.doc.toString() ?? body;
      const comment = await createPageComment(workspaceId, page.id, {
        note,
        anchor: {
          anchor_text: commentPreview.selectedText,
          context_after: doc.slice(commentPreview.to, commentPreview.to + 160),
          context_before: doc.slice(Math.max(0, commentPreview.from - 160), commentPreview.from),
          version_id: page.version_id,
          char_offset_hint: commentPreview.from,
        },
      });
      closeCommentPreview({ restoreFocus: true });
      setStatus(
        t("editor.commentCreated", {
          defaultValue: "Comment created for review {{id}}.",
          id: comment.review_item_id.slice(0, 8),
        }),
      );
    } catch (exc) {
      setStatus(
        apiErrorMessage(
          exc,
          t("editor.commentCreationFailed", {
            defaultValue: "Comment creation failed",
          }),
        ),
      );
      setCommentSubmitting(false);
    }
  }

  function closeAiInlineEdit(options: CloseAiInlineOptions = {}) {
    setAiInline(null);
    if (options.restoreFocus) {
      window.setTimeout(() => editorViewRef.current?.focus(), 0);
    }
  }

  function handleAiInlineKeyDown(event: ReactKeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault();
      closeAiInlineEdit({ restoreFocus: true });
    }
  }

  function hideInlineToolbar() {
    setInlineToolbar((current) => current.visible ? { ...current, visible: false } : current);
  }

  function syncInlineToolbar(view: EditorViewType) {
    const selection = view.state.selection.main;
    setActiveCommandStates(commandStatesForSelection(view));
    if (selection.empty) {
      hideInlineToolbar();
      return;
    }
    const sourcePane = view.dom.closest<HTMLElement>(".source-pane");
    const selectionBox = view.coordsAtPos(selection.from);
    if (!sourcePane || !selectionBox) {
      hideInlineToolbar();
      return;
    }
    const viewportWidth = window.innerWidth || document.documentElement.clientWidth;
    const viewportHeight = window.innerHeight || document.documentElement.clientHeight;
    const maxLeft = Math.max(
      INLINE_TOOLBAR_MARGIN,
      viewportWidth - INLINE_TOOLBAR_ESTIMATED_WIDTH - INLINE_TOOLBAR_MARGIN,
    );
    // Keep the floating selection controls inside the source pane so a
    // first-line selection cannot cover the persistent ActionBar above it.
    const minTop = Math.max(
      INLINE_TOOLBAR_MARGIN,
      sourcePane.getBoundingClientRect().top + INLINE_TOOLBAR_MARGIN,
    );
    const selectionTop = selectionBox.top;
    const topAboveSelection =
      selectionTop - INLINE_TOOLBAR_ESTIMATED_HEIGHT - INLINE_TOOLBAR_MARGIN;
    const topBelowSelection = selectionBox.bottom + INLINE_TOOLBAR_MARGIN;
    const maxTop = Math.max(
      INLINE_TOOLBAR_MARGIN,
      viewportHeight - INLINE_TOOLBAR_ESTIMATED_HEIGHT - INLINE_TOOLBAR_MARGIN,
    );
    setInlineToolbar({
      visible: true,
      left: clamp(selectionBox.left, INLINE_TOOLBAR_MARGIN, maxLeft),
      top: topAboveSelection >= minTop
        ? topAboveSelection
        : clamp(topBelowSelection, minTop, Math.max(minTop, maxTop)),
    });
  }

  function syncSlashBlockMenu(view: EditorViewType) {
    const { head } = view.state.selection.main;
    const line = view.state.doc.lineAt(head);
    const beforeCursor = view.state.doc.sliceString(line.from, head);
    const afterCursor = view.state.doc.sliceString(head, line.to);
    const slashMatch = /^\/([\w\s-]*)$/.exec(beforeCursor);
    if (!slashMatch || afterCursor.trim()) {
      if (blockMenuTriggerRef.current === "slash") {
        closeBlockMenu();
      }
      return;
    }
    openBlockMenu({
      query: slashMatch[1],
      trigger: "slash",
      range: { from: line.from, to: line.to },
    });
  }

  function openBlockMenuAtSelection(view = editorViewRef.current) {
    if (activeEditorMode !== "source") {
      setEditorMode("source");
    }
    const targetView = view ?? editorViewRef.current;
    if (!targetView) {
      return;
    }
    openBlockMenu({
      query: "",
      trigger: "manual",
      range: blockInsertRangeForSelection(targetView),
    });
  }

  function openBlockMenu({
    query,
    trigger,
    range,
  }: {
    query: string;
    trigger: "manual" | "slash";
    range: { from: number; to: number } | null;
  }) {
    blockMenuTriggerRef.current = trigger;
    blockMenuRangeRef.current = range;
    setBlockMenuTrigger(trigger);
    setBlockMenuQuery(query);
  }

  function closeBlockMenu() {
    blockMenuTriggerRef.current = null;
    blockMenuRangeRef.current = null;
    setBlockMenuTrigger(null);
    setBlockMenuQuery("");
    setBlockMenuPosition(null);
  }

  function closeEmojiPicker(options: CloseAiInlineOptions = {}) {
    setEmojiPicker(null);
    if (options.restoreFocus) {
      window.setTimeout(() => editorViewRef.current?.focus(), 0);
    }
  }

  function insertBlock(entry: BlockMenuEntry) {
    const view = editorViewRef.current;
    if (!view) {
      return;
    }
    const range = blockMenuRangeRef.current ?? blockInsertRangeForSelection(view);
    const insertPrefix = blockMenuRangeRef.current ? "" : blockInsertPrefix(view, range);
    if (
      blockMenuTriggerRef.current === "slash" &&
      entry.commandId &&
      entry.commandId !== "table" &&
      entry.commandId !== "math"
    ) {
      executeEditorCommand(entry.commandId, view, { replaceRange: range });
      return;
    }
    if (entry.id === "image" || entry.id === "attach") {
      if (mediaUploadCapabilityState !== "ready") {
        setStatus(t("editor.imageUploadCapabilitiesUnavailable", {
          defaultValue: "Current media upload limits are unavailable. Try again after they load.",
        }));
        closeBlockMenu();
        view.focus();
        return;
      }
      pendingImageInsertRef.current = { insertPrefix, range };
      closeBlockMenu();
      imageFileInputRef.current?.click();
      view.focus();
      return;
    }
    if (entry.id === "emoji") {
      const position = blockMenuPosition ?? floatingPositionForRange(view, range);
      setEmojiPicker({
        insertPrefix,
        range,
        left: position.left,
        top: position.top,
      });
      closeBlockMenu();
      view.focus();
      return;
    }
    const snippet = blockSnippet(entry.template);
    const insertText = `${insertPrefix}${snippet.text}`;
    const cursor = range.from + insertPrefix.length + snippet.cursorOffset;
    view.dispatch({
      changes: { from: range.from, to: range.to, insert: insertText },
      selection: { anchor: cursor, head: cursor },
      scrollIntoView: true,
    });
    closeBlockMenu();
    view.focus();
  }

  function insertEmoji(emoji: string) {
    const view = editorViewRef.current;
    if (!view || !emojiPicker) {
      return;
    }
    const insertText = `${emojiPicker.insertPrefix}${emoji}`;
    const cursor = emojiPicker.range.from + insertText.length;
    view.dispatch({
      changes: { from: emojiPicker.range.from, to: emojiPicker.range.to, insert: insertText },
      selection: { anchor: cursor, head: cursor },
      scrollIntoView: true,
    });
    closeEmojiPicker({ restoreFocus: true });
  }

  function handleImageFileInput(event: ReactChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.currentTarget.files ?? []);
    event.currentTarget.value = "";
    const view = editorViewRef.current;
    const pending = pendingImageInsertRef.current;
    pendingImageInsertRef.current = null;
    if (files.length === 0) {
      view?.focus();
      return;
    }
    if (!view || !pending) {
      setStatus(
        t("editor.imageUploadEditorUnavailable", {
          defaultValue: "Image upload failed because the editor is not ready.",
        }),
      );
      return;
    }
    if (!insertImageFilesAtRange(
      view,
      files,
      imageUploadOptions,
      pending.range,
      pending.insertPrefix,
    )) {
      setStatus(t("editor.imageUploadUnsupported", {
        defaultValue:
          "Choose an image format allowed by the current workspace upload policy.",
      }));
      view.focus();
    }
  }

  function cancelImageUpload(marker: string) {
    cancelQueuedImageUpload(imageUploadOptions, marker);
  }

  function cancelAllContextImageUploads() {
    cancelAllImageUploads(imageUploadOptions);
  }

  function retryContextImageUpload(marker: string) {
    const upload = imageUploadEntries.find((entry) => entry.marker === marker);
    const view = editorViewRef.current;
    if (
      !upload ||
      !view ||
      (upload.status !== "failed" && upload.status !== "cancelled" &&
        upload.status !== "outcome-unknown")
    ) {
      return;
    }
    setStatus(null);
    if (!canRetryImageUpload(imageUploadOptions, marker)) {
      setStatus(t("editor.imageUploadPolicyRetryBlocked", {
        defaultValue: "The original batch must pass the refreshed upload limits before this item can retry.",
      }));
      return;
    }
    if (!retryImageUpload(view, upload, imageUploadOptions)) {
      setStatus(t("editor.imageUploadRetryMissing", {
        defaultValue: "The upload insertion slot was removed. Insert the image again.",
      }));
    }
    if (mediaUploadCapabilityState !== "ready") {
      setStatus(t("editor.imageUploadCapabilitiesUnavailable", {
        defaultValue: "Current media upload limits are unavailable. Try again after they load.",
      }));
      view?.focus();
      return;
    }
  }

  function retryFailedContextImageUploads() {
    const view = editorViewRef.current;
    if (!view) return;
    setStatus(null);
    for (const upload of imageUploadEntries) {
      if (upload.status === "failed" && upload.insertionSlotAvailable !== false &&
          canRetryImageUpload(imageUploadOptions, upload.marker)) {
        retryImageUpload(view, upload, imageUploadOptions);
      }
    }
  }

  function removeContextImageUpload(marker: string) {
    const upload = imageUploadEntries.find((entry) => entry.marker === marker);
    const view = editorViewRef.current;
    if (!upload || !view) return;
    if (removeImageUpload(view, upload, imageUploadOptions)) {
      setImageUploadEntries((current) =>
        current.filter((entry) => entry.marker !== marker),
      );
      setStatus(null);
      // Others' text held back while images were pending shows now, unless
      // the person has unsaved text (the next save merges it then).
      const target = editablePageRef.current;
      if (target && !hasPendingUploadSlots() && !draftDiffersFromSaved(latestDraftRef.current) &&
          serverTextUnshown()) {
        showServerDraft(target);
      }
    }
  }

  function handleBlockMenuKeyDown(event: ReactKeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault();
      closeBlockMenu();
      editorViewRef.current?.focus();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (filteredBlockEntries.length === 0) {
        return;
      }
      setHighlightedBlockIndex((current) =>
        Math.min(current + 1, filteredBlockEntries.length - 1),
      );
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      setHighlightedBlockIndex((current) => Math.max(current - 1, 0));
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      const entry = filteredBlockEntries[highlightedBlockIndex];
      if (entry) {
        insertBlock(entry);
      }
    }
  }

  // See note on saveRef above (FP-C2): bind these refs after commit so
  // discarded renders cannot leak phantom-render closures.
  useLayoutEffect(() => {
    commandRef.current = executeEditorCommand;
    openBlockMenuAtSelectionRef.current = openBlockMenuAtSelection;
    syncInlineToolbarRef.current = syncInlineToolbar;
    syncSlashBlockMenuRef.current = syncSlashBlockMenu;
  });

  const contextRailLabel = t("editor.rail.context", { defaultValue: "Context" });
  const contextExplorerLabel = t("editor.explorer", { defaultValue: "Explorer" });
  const contextRailStyle = { "--workspace-left-w": `${contextRail.width}px` } as CSSProperties;
  const openContextRail = () => {
    contextRail.setOpen(true);
    setContextRailOpen(true);
  };
  const navigationRail = focusMode ? null : (
    <>
      {compactChrome ? null : (
        <button
          aria-controls="page-editor-context-rail"
          aria-expanded={contextRailOpen}
          aria-label={t("editor.openExplorer", {
            defaultValue: "Open Context explorer",
          })}
          className="workspace-mobile-drawer-toggle icon-button text-button"
          onClick={openContextRail}
          ref={contextRailToggleRef}
          type="button"
        >
          <PanelVisibilityIcon side="left" action="show" size={16} />
          <span>{contextExplorerLabel}</span>
        </button>
      )}
      {contextRailUsesDrawer && contextRailOpen ? (
        <button
          aria-label={t("editor.closeExplorer", {
            defaultValue: "Close Context explorer",
          })}
          className="workspace-mobile-drawer-scrim"
          onClick={closeContextRail}
          type="button"
        />
      ) : null}
      {contextRail.open || contextRailUsesDrawer ? <MobileDrawer
        id="page-editor-context-rail"
        label={contextRailLabel}
        mobileLayout={contextRailUsesDrawer}
        mobileOpen={contextRailUsesDrawer ? contextRailOpen : true}
        ref={contextRailRef}
      >
        <div className="editor-navigation-drawer-content">
          {contextRailUsesDrawer ? (
            <header className="editor-navigation-drawer-header">
              <strong>{contextRailLabel}</strong>
              <button
                aria-label={t("editor.closeExplorer", {
                  defaultValue: "Close Context explorer",
                })}
                className="icon-button"
                onClick={closeContextRail}
                type="button"
              >
                <X aria-hidden="true" size={18} />
              </button>
            </header>
          ) : null}
          <TreeRail
            favoriteScope={actorId && workspaceId ? { actorId, workspaceId } : undefined}
            title={contextRailLabel}
            accent="context"
            nodes={contextTree}
            activeTargetId={page?.id ?? null}
            activeNodeId={contextActiveNodeId}
            expandedNodeIds={contextExpandedNodeIds}
            forceActivePathExpanded={false}
            emptyLabel={t("editor.rail.contextEmpty", { defaultValue: "No Context tree nodes" })}
            hideSystemRootNodes
            expandWidthAtMax={contextRail.expandWidthAtMax}
            expandWidthLabel={contextRail.expandWidthAtMax
              ? t("shell:panel.resetWidth", { defaultValue: "Reset Explorer width", label: contextExplorerLabel })
              : t("shell:panel.widen", { defaultValue: "Widen Explorer", label: contextExplorerLabel })}
            onExpandWidth={contextRailUsesDrawer ? undefined : contextRail.expandWidth}
            onClose={contextRailUsesDrawer ? undefined : () => contextRail.setOpen(false)}
            onExpandedNodeIdsChange={setContextExpandedNodeIds}
            onRefresh={refreshContextTree}
            onSelectTarget={(node) => {
              if (contextRailUsesDrawer) {
                closeContextRail();
              }
              selectContextTreeNode(node);
            }}
          />
        </div>
      </MobileDrawer> : (
        <button
          aria-label={t("shell:panel.show", { defaultValue: "Show Explorer", label: contextExplorerLabel })}
          className="workspace-panel-restore workspace-panel-restore-left"
          onClick={() => contextRail.setOpen(true)}
          type="button"
        >
          <PanelVisibilityIcon side="left" action="show" size={16} />
          <span>{contextExplorerLabel}</span>
        </button>
      )}
    </>
  );

  if (pageLoadState === "loading") {
    return (
      <div
        className={`page-workspace ${focusMode ? "focus-mode" : ""}`}
        data-compact-editor={compactChrome ? "true" : undefined}
        data-focus-mode={focusMode ? "on" : "off"}
        style={contextRailStyle}
      >
        {navigationRail}
        <section className="editor-panel">
          <header className="editor-header">
            <div className="editor-header-lead">
              <Breadcrumbs
                ariaLabel={t("editor.location", { defaultValue: "Page location" })}
                items={editorBreadcrumbItems}
              />
              <p className="meta-line">
                {t("editor.loadingPage", { defaultValue: "Loading page" })}
              </p>
            </div>
            <div className="reader-actions">
              <button
                aria-label={t("editor.close")}
                className="icon-button"
                onClick={closeEditor}
                type="button"
              >
                <X size={16} aria-hidden="true" />
              </button>
            </div>
          </header>
          <div className="empty-state empty-state-rich">
            <h2>{t("editor.loadingPage", { defaultValue: "Loading page" })}</h2>
          </div>
        </section>
      </div>
    );
  }

  if (mode === "edit" && pageLoadState === "not_found") {
    return (
      <div
        className={`page-workspace ${focusMode ? "focus-mode" : ""}`}
        data-focus-mode={focusMode ? "on" : "off"}
        style={contextRailStyle}
      >
        {navigationRail}
        <section className="editor-panel">
          <header className="editor-header">
            <div className="editor-header-lead">
              <Breadcrumbs
                ariaLabel={t("editor.location", { defaultValue: "Page location" })}
                items={editorBreadcrumbItems}
              />
            </div>
            <div className="reader-actions">
              <button
                aria-label={t("editor.close")}
                className="icon-button"
                onClick={closeEditor}
                type="button"
              >
                <X size={16} aria-hidden="true" />
              </button>
            </div>
          </header>
          {/* Same copy and same action order as the route-level 404
              (NotFoundScreen); only the heading level differs, because this one
              sits inside the editor chrome under the breadcrumb. */}
          <div className="empty-state empty-state-rich">
            <h2>
              {t("notFound.title", {
                ns: "shell",
                defaultValue: "We couldn't find that page",
              })}
            </h2>
            <p>
              {t("notFound.body", {
                ns: "shell",
                defaultValue:
                  "The link may be mistyped or out of date. Use the navigation, or jump back to a known place.",
              })}
            </p>
            <div className="empty-state-actions">
              <Link className="icon-button text-button primary" to={workspacePath(routeWorkspaceId, "dashboard")}>
                {t("notFound.backToDashboard", {
                  ns: "shell",
                  defaultValue: "Back to dashboard",
                })}
              </Link>
              <Link className="icon-button text-button" to={workspacePath(routeWorkspaceId, "context")}>
                {t("notFound.openContext", {
                  ns: "shell",
                  defaultValue: "Open Context",
                })}
              </Link>
            </div>
          </div>
        </section>
      </div>
    );
  }

  if (pageLoadState === "error" || pageLoadState === "read_only") {
    return (
      <div
        className={`page-workspace ${focusMode ? "focus-mode" : ""}`}
        data-focus-mode={focusMode ? "on" : "off"}
        style={contextRailStyle}
      >
        {navigationRail}
        <section className="editor-panel">
          <header className="editor-header">
            <div className="editor-header-lead">
              <Breadcrumbs
                ariaLabel={t("editor.location", { defaultValue: "Page location" })}
                items={editorBreadcrumbItems}
              />
            </div>
            <div className="reader-actions">
              <button
                aria-label={t("editor.close")}
                className="icon-button"
                onClick={closeEditor}
                type="button"
              >
                <X size={16} aria-hidden="true" />
              </button>
            </div>
          </header>
          <div className="empty-state empty-state-rich" role="alert">
            <h2>{pageLoadState === "read_only"
              ? t("editor.editingUnavailable")
              : t("editor.loadFailed", { defaultValue: "Load failed" })}</h2>
            <p>
              {pageLoadState === "read_only" ? t("editor.editingUnavailableBody") : t("editor.loadFailedBody", {
                defaultValue:
                  "This page could not be loaded, so editing is disabled to protect its existing content.",
              })}
            </p>
            <div className="empty-state-actions">
              {pageLoadState === "read_only" ? (
                <Link className="icon-button text-button primary" to={contextPageHref(routeWorkspaceId, pageId)}>
                  {t("editor.viewPage")}
                </Link>
              ) : null}
              <Link className={`icon-button text-button${pageLoadState === "error" ? " primary" : ""}`} to={workspacePath(routeWorkspaceId, "context")}>
                {t("editor.returnToContext", { defaultValue: "Return to Context" })}
              </Link>
            </div>
          </div>
        </section>
      </div>
    );
  }

  const editorModeTabs = (
    <div
      className="segmented-control compact editor-mode-tabs"
      role="tablist"
      aria-label={t("editor.editorModeAria", { defaultValue: "Editor mode" })}
      onKeyDown={handleModeTabKeyDown}
      tabIndex={-1}
    >
      <button
        aria-controls="page-editor-source-panel"
        aria-selected={activeEditorMode === "source"}
        className={activeEditorMode === "source" ? "active" : ""}
        id="page-editor-source-tab"
        onClick={() => setEditorMode("source")}
        role="tab"
        tabIndex={activeEditorMode === "source" ? 0 : -1}
        title={t("editor.sourceModeTitle", { defaultValue: "Source mode (Ctrl+E)" })}
        type="button"
      >
        {t("editor.sourceModeLabel", { defaultValue: "Source" })}
      </button>
      <button
        aria-controls="page-editor-reading-panel"
        aria-selected={activeEditorMode === "reading"}
        className={activeEditorMode === "reading" ? "active" : ""}
        id="page-editor-reading-tab"
        onClick={() => setEditorMode("reading")}
        role="tab"
        tabIndex={activeEditorMode === "reading" ? 0 : -1}
        title={t("editor.readingModeTitle", { defaultValue: "Reading mode (Ctrl+E)" })}
        type="button"
      >
        {t("editor.readingModeLabel", { defaultValue: "Reading" })}
      </button>
      {!singlePaneViewport ? (
        <button
          aria-controls="page-editor-source-panel page-editor-reading-panel"
          aria-selected={activeEditorMode === "split"}
          className={activeEditorMode === "split" ? "active" : ""}
          id="page-editor-split-tab"
          onClick={() => setEditorMode("split")}
          role="tab"
          tabIndex={activeEditorMode === "split" ? 0 : -1}
          title={t("editor.splitModeTitle", { defaultValue: "Split mode (Ctrl+E)" })}
          type="button"
        >
          {t("editor.splitModeLabel", { defaultValue: "Split" })}
        </button>
      ) : null}
    </div>
  );
  const referencesControl = (
    <ReferencesControl
      anchorRef={compactChrome ? compactMoreButtonRef : undefined}
      references={editorReferences}
      unresolved={unresolvedInlineCitations}
      checkingLocators={previewLinks.checking}
      open={referencesOpen}
      onOpenChange={setReferencesOpen}
      disabled={!isEditorReady || isSaving || referenceBusy || referenceRetryAvailable}
      retryDisabled={isSaving || referenceBusy}
      onRetry={referenceRetryAvailable ? () => {
        const pending = pendingReferenceCommandRef.current;
        if (pending) void mutateReferences(pending.target, pending.operation);
      } : undefined}
      onReconcile={referenceRetryAvailable ? () => { void reconcileReferenceCommand(); } : undefined}
      onAdd={() => { setReferencesOpen(false); setReferenceQuery(""); openReferencePicker("metadata"); }}
      onInsert={(reference) => {
        setReferencesOpen(false);
        referenceRangeRef.current = null;
        if (reference) insertReference(reference); else { setReferenceQuery(""); openReferencePicker("inline"); }
      }}
      onRemove={(reference) => {
        const target = reference.metadata_id ? { reference_id: reference.metadata_id }
          : reference.target_id ? { target_kind: reference.target_kind, target_id: reference.target_id } : null;
        if (target) void mutateReferences(target, "remove");
      }}
      onConvertLink={() => { setReferencesOpen(false); convertSelectedReference(); }}
      onLocate={(offset) => {
        setReferencesOpen(false);
        if (activeEditorMode === "reading") setEditorMode("source");
        const view = editorViewRef.current;
        if (view) { view.dispatch({ selection: { anchor: Math.min(offset, view.state.doc.length) }, scrollIntoView: true }); view.focus(); }
      }}
    />
  );
  const editorActionBar = (
    <EditorActionBar
      commandStates={activeCommandStates}
      isMobile={compactActionBarViewport}
      labels={{
        more: t("editor.actionBar.more", { defaultValue: "More editor actions" }),
        moreMenu: t("editor.actionBar.moreMenu", { defaultValue: "More editor actions" }),
        moreShort: t("editor.actionBar.moreShort", { defaultValue: "More" }),
        readingDisabledReason: t("editor.actionBar.readingDisabled", {
          defaultValue: "Editing commands are unavailable in Reading mode.",
        }),
        toolbar: t("editor.actionBar.toolbar", { defaultValue: "Editor actions" }),
      }}
      mode={activeEditorMode}
      onCommand={(commandId) => executeEditorCommand(commandId)}
      resolveLabel={(labelKey, fallbackLabel) =>
        t(labelKey, { defaultValue: fallbackLabel })
      }
    />
  );
  const draftSaving = saveState === "saving" || saveState === "saving_with_newer_edits";
  // Re-saving rebuilds a draft's stale block map. A finished version is not
  // copied into a draft for it: nothing changed, so nothing is started.
  const staleDraftBlockMap = page?.version_status === "draft" && Boolean(page.block_map_stale);
  const canSaveDraft = !saveBlockedReason && (
    saveState === "dirty" || (saveState === "clean" && staleDraftBlockMap)
  );
  const renderSyncPill = (compact: boolean) => (
    <SyncPill
      state={saveState}
      publicationState={publicationState}
      isReady={isEditorReady}
      hasPersistedPage={Boolean(page)}
      lastSavedAt={lastSavedAt}
      now={saveRelativeNow}
      onRetry={() => void save({ publish: hasPreparedPublication })}
      blockedReason={saveBlockedReason}
      compact={compact}
      startingFrom={page && isFinishedVersion(page)
        ? page.version_id === page.current_published_version_id
          ? { publishedVersionNo: page.published_version_no ?? null }
          : { publishedVersionNo: null }
        : null}
    />
  );
  const closeEditorButton = (
    <button
      aria-label={t("editor.close")}
      className="icon-button"
      onClick={closeEditor}
      type="button"
    >
      <X size={16} aria-hidden="true" />
    </button>
  );
  const titleInCompactBar = compactChrome && compactTitleInBarViewport;
  const titleField = (
    <textarea
      aria-describedby={titleValidationMessage ? "editor-title-validation" : undefined}
      aria-invalid={
        titleValidationMessage && title.trim().length === 0 ? "true" : undefined
      }
      aria-label={t("editor.titleAria", { defaultValue: "Title" })}
      className="editor-title-input"
      data-testid="page-title-editor"
      {...textInputLimit(TITLE_MAX_LENGTH)}
      onBlur={() => setTitleValidationRequested(true)}
      onChange={(event) => updateTitle(event.currentTarget.value)}
      onFocus={compactChrome ? fitTitleHeight : undefined}
      onKeyDown={handleTitleKeyDown}
      placeholder={t("editor.titlePlaceholder", { defaultValue: "Untitled" })}
      ref={titleRef}
      rows={1}
      value={title}
    />
  );
  const pageShareControl = page ? (
    <PagePublicShareControl
      canPublish={
        workspaceRole === "owner" ||
        (workspaceVisibility === "public" && workspaceRole === "editor")
      }
      canUnpublish={
        workspaceRole === "owner" || workspaceRole === "editor"
      }
      isPublic={Boolean(page.is_public)}
      onPublicChange={(isPublic) =>
        setPage((current) => current ? { ...current, is_public: isPublic } : current)
      }
      pageId={page.id}
      publishDisabledReason={
        !page.current_published_version_id
          ? t("reader.visibilityNeedsPublishedVersion")
          : null
      }
      publishedVersionId={page.current_published_version_id ?? null}
      publishedVersionNo={page.published_version_no ?? null}
      workspaceId={workspaceId}
      slug={page.slug}
      workspaceSlug={workspaceSlug}
      workspaceVisibility={workspaceVisibility}
    />
  ) : null;
  const shareLabel = t("editor.share", { defaultValue: "Share" });
  const referencesAttention = referencesNeedAttention(
    editorReferences,
    unresolvedInlineCitations,
    previewLinks.checking,
    referenceRetryAvailable,
  );
  const overflowGroups: EditorOverflowEntry[][] = [
    [
      {
        ariaDisabled: Boolean(saveBlockedReason),
        disabled: (!canSaveDraft && !saveBlockedReason) || draftSaving,
        icon: <Save aria-hidden="true" size={18} />,
        id: "save",
        label: t("editor.saveDraft", { defaultValue: "Save draft" }),
        onSelect: () => void save({ publish: false }),
        title: saveBlockedReason ?? undefined,
      },
      ...(compactReviewInMenu
        ? [{
            disabled: !canRequestReview || draftSaving,
            icon: <Send aria-hidden="true" size={18} />,
            id: "review",
            label: t("editor.requestReview"),
            onSelect: () => void requestReview(),
          }]
        : []),
      ...(pageShareControl
        ? [{
            id: "share",
            node: (
              <details className="editor-share-control">
                <summary className="editor-overflow-row">
                  <Share2 aria-hidden="true" size={18} />
                  <span>{shareLabel}</span>
                </summary>
                {pageShareControl}
              </details>
            ),
          }]
        : []),
    ],
    [
      ...(compactActionBarViewport
        ? [{
            icon: <PanelVisibilityIcon side="left" action="show" size={18} />,
            id: "explorer",
            label: contextExplorerLabel,
            onSelect: openContextRail,
          }]
        : []),
      {
        icon: <Settings2 aria-hidden="true" size={18} />,
        id: "properties",
        label: t("editor.pageProperties", { defaultValue: "Page properties" }),
        onSelect: () => setPropertiesOpen(true),
      },
      {
        disabled: formatting || isSaving,
        icon: <Wand2 aria-hidden="true" size={18} />,
        id: "format",
        label: t("editor.formatDocumentAria", { defaultValue: "Format document" }),
        onSelect: () => void handleFormatNow(),
      },
      {
        ariaLabel: t(referencesAttention ? "references.triggerAttention" : "references.trigger", {
          count: editorReferences.length,
        }),
        attention: referencesAttention,
        badge: editorReferences.length,
        icon: <BookOpen aria-hidden="true" size={18} />,
        id: "references",
        label: t("references.title"),
        onSelect: () => setReferencesOpen(true),
      },
      ...(page
        ? [{
            icon: <Images aria-hidden="true" size={18} />,
            id: "media",
            label: t("editor.managePageMedia", { defaultValue: "Manage page media" }),
            onSelect: () => setMediaManagerOpen(true),
          }]
        : []),
      {
        icon: <Keyboard aria-hidden="true" size={18} />,
        id: "shortcuts",
        label: t("editor.keyboardShortcutsAria", { defaultValue: "Keyboard shortcuts" }),
        onSelect: () => setShortcutHelpOpen(true),
      },
      ...(activeEditorMode === "split"
        ? [{
            icon: <Link2 aria-hidden="true" size={18} />,
            id: "linked-scrolling",
            label: t("editor.linkedScrolling", { defaultValue: "Linked scrolling" }),
            onSelect: () => setLinkedScrolling((current) => !current),
            pressed: linkedScrolling,
          }]
        : []),
    ],
  ];

  return (
    <div
      className={`page-workspace ${focusMode ? "focus-mode" : ""}`}
      data-compact-editor={compactChrome ? "true" : undefined}
      data-focus-mode={focusMode ? "on" : "off"}
      data-keyboard-open={compactChrome && compactKeyboardOpen && !propertiesOpen ? "true" : undefined}
      style={contextRailStyle}
      data-save-state={saveState}
    >
      {navigationRail}
      {overflowOpen && compactChrome ? (
        <EditorOverflowPanel
          anchorLeft={overflowAnchorLeft}
          closeLabel={t("editor.overflow.close")}
          groups={overflowGroups}
          header={(
            <>
              <strong className="editor-overflow-title">
                {title.trim() || t("editor.titlePlaceholder", { defaultValue: "Untitled" })}
              </strong>
              <Breadcrumbs
                ariaLabel={t("editor.location", { defaultValue: "Page location" })}
                items={editorBreadcrumbItems}
              />
              {renderSyncPill(false)}
              <p className="meta-line">
                {editorMeta(page, hasUnsavedChanges, t, savedJustNow)}
              </p>
            </>
          )}
          label={t("editor.overflow.label")}
          onClose={closeOverflow}
          presentation={compactActionBarViewport ? "sheet" : "menu"}
          triggerRef={compactMoreButtonRef}
        />
      ) : null}
      <section className="editor-panel" data-title-placement={titleInCompactBar ? "bar" : undefined}>
        {compactChrome ? (
          <EditorCompactBar
            actions={(
              <EditorPublicationActions
                actions={["publish", "review"]}
                canRequestReview={Boolean(canRequestReview)}
                onRequestReview={() => void requestReview()}
                canPublish={canPublishFromEditor}
                canSave={canSaveDraft}
                saveDisabledReason={saveBlockedReason}
                saving={draftSaving}
                onPublish={() => void save({ publish: true })}
                onSave={() => void save({ publish: false })}
                publishLabel={editorPublishLabel}
                webPublished={Boolean(page?.is_public)}
              />
            )}
            close={closeEditorButton}
            fitKey={`${saveState}:${publicationState}:${isEditorReady}:${savedJustNow}:${i18n.language}:${titleInCompactBar}:${activeEditorMode}:${Boolean(page?.is_public)}`}
            lead={(
              <>
                {compactActionBarViewport ? null : (
                  <button
                    aria-controls="page-editor-context-rail"
                    aria-expanded={contextRailOpen}
                    aria-label={t("editor.openExplorer", {
                      defaultValue: "Open Context explorer",
                    })}
                    className="icon-button editor-compact-explorer"
                    onClick={openContextRail}
                    ref={contextRailToggleRef}
                    title={contextExplorerLabel}
                    type="button"
                  >
                    <PanelVisibilityIcon side="left" action="show" size={16} />
                  </button>
                )}
                <button
                  aria-expanded={overflowOpen}
                  aria-haspopup="dialog"
                  aria-label={t("editor.overflow.open")}
                  className="icon-button editor-compact-more"
                  onClick={(event) => {
                    setOverflowAnchorLeft(Math.round(event.currentTarget.getBoundingClientRect().left));
                    setOverflowOpen((current) => !current);
                  }}
                  ref={setCompactMoreButton}
                  title={t("editor.overflow.open")}
                  type="button"
                >
                  <MoreHorizontal aria-hidden="true" size={18} />
                </button>
                {editorModeTabs}
              </>
            )}
            message={renderSyncPill(true)}
            onReviewInMenuChange={setCompactReviewInMenu}
            title={titleInCompactBar ? <span aria-hidden="true" className="editor-compact-bar-title-slot" /> : null}
          />
        ) : (
        <header className="editor-header">
          <div className="editor-header-lead">
            <Breadcrumbs
              ariaLabel={t("editor.location", { defaultValue: "Page location" })}
              items={editorBreadcrumbItems}
            />
            <p className="meta-line">
              {editorMeta(page, hasUnsavedChanges, t, savedJustNow)}
            </p>
          </div>
          <div className="reader-actions">
            {!focusMode ? renderSyncPill(false) : null}
            {!focusMode ? (
              <EditorPublicationActions
                canRequestReview={Boolean(canRequestReview)}
                onRequestReview={() => void requestReview()}
                canPublish={canPublishFromEditor}
                canSave={canSaveDraft}
                saveDisabledReason={saveBlockedReason}
                saving={draftSaving}
                onPublish={() => void save({ publish: true })}
                onSave={() => void save({ publish: false })}
                publishLabel={editorPublishLabel}
                webPublished={Boolean(page?.is_public)}
              />
            ) : null}
            {!focusMode && page ? (
              <details className="editor-share-control">
                <summary className="icon-button text-button">
                  {shareLabel}
                </summary>
                {pageShareControl}
              </details>
            ) : null}
            {closeEditorButton}
          </div>
        </header>
        )}
        {status ? <StatusBanner tone="warning">{status}</StatusBanner> : null}
        {shownEditorMerge?.reference_limit ? (
          <StatusBanner tone="warning">{formatContextMergeReferenceLimit(tContext, shownEditorMerge.reference_limit)}</StatusBanner>
        ) : shownEditorMerge?.kind === "automatic_merge" && shownEditorMerge.result ? (
          <StatusBanner tone="info">
            <div className="editor-merge-result">
              <span>{t("context:versionBar.mergeAutomatic")}</span>
              <details>
                <summary>{t("context:versionBar.mergeShowResult")}</summary>
                <MarkdownView body={shownEditorMerge.result.body_md} references={shownEditorMerge.result_references ?? undefined}
                  workspaceId={workspaceId ?? undefined} />
              </details>
            </div>
          </StatusBanner>
        ) : shownEditorMerge?.kind === "conflict" ? (
          <StatusBanner tone="warning">
            {t("context:versionBar.mergeConflict", {
              count: mergeOverlapCount(shownEditorMerge),
            })}
          </StatusBanner>
        ) : null}
        {staleDraftBlockMap ? (
          <StatusBanner tone="warning">{t("editor.blockMapStaleWarning")}</StatusBanner>
        ) : null}
        {stalePublishState !== "idle" ? (
          <StatusBanner
            tone="warning"
            action={
              <button
                aria-describedby={reloadDiscardWarning ? stalePublishReloadWarningId : undefined}
                className="inline-action"
                disabled={stalePublishState === "reloading"}
                onClick={() => void reloadAfterStalePublish()}
                type="button"
              >
                {stalePublishState === "reloading"
                  ? t("editor.publishStaleReloading", {
                      defaultValue: "Reloading current draft",
                    })
                  : t("shell:actions.refresh")}
              </button>
            }
          >
            {stalePublishState === "error"
              ? t("editor.publishStaleReloadFailed", {
                  defaultValue:
                    "The current draft could not be reloaded. Publishing remains blocked; try again.",
                })
              : t("editor.publishStaleDraft", {
                  defaultValue:
                    "This draft is no longer the latest one for this page. Reload to publish the current draft.",
                })}
            {reloadDiscardWarning ? <div id={stalePublishReloadWarningId}>{reloadDiscardWarning}</div> : null}
          </StatusBanner>
        ) : null}
        <ContextImageUploadStatusRegion
          batches={imageUploadBatches}
          entries={imageUploadEntries}
          onCancel={cancelImageUpload}
          onCancelAll={cancelAllContextImageUploads}
          onRemove={removeContextImageUpload}
          onRetry={retryContextImageUpload}
          onRetryFailed={retryFailedContextImageUploads}
        />
        {startOffer && !conflict && page?.version_status === "draft" ? (
          <StatusBanner
            tone="info"
            action={
              <span className="banner-actions">
                <button
                  className="inline-action"
                  disabled={isSaving || resolvingClosed || !startMergeReady || startMergeReferenceLimit != null}
                  onClick={() => startMergeReady && void bringStartIntoSharedDraft(page.version_id,
                    startOffer.commitVersionId, { fromConflict: false, preview: startMergeReady })}
                  type="button"
                >
                  {t("editor.startOfferMerge")}
                </button>
                <button className="inline-action" onClick={() => setStartOffer(null)} type="button">
                  {t("editor.startOfferDismiss")}
                </button>
              </span>
            }
          >
            {startOffer.versionNo != null
              ? t("editor.startOffer", { version: startOffer.versionNo })
              : t("editor.startOfferUnnumbered")}
            {startMergeView}
          </StatusBanner>
        ) : null}
        {conflict ? (
          <StatusBanner
            tone="warning"
            action={
              <span className="banner-actions">
                {conflict.kind === "merge" ? (
                  <button className="inline-action" disabled={isSaving} onClick={combineChanges} type="button">
                    {t("editor.combineChanges")}
                  </button>
                ) : null}
                {conflict.kind === "closed" || conflict.kind === "slot" ? (
                  <>
                    <button
                      className="inline-action"
                      disabled={isSaving || resolvingClosed || (conflict.kind === "slot" && (!startMergeReady || startMergeReferenceLimit != null))}
                      onClick={() => void (conflict.kind === "slot"
                        ? startMergeReady && bringStartIntoSharedDraft(conflict.draftVersionId, conflict.commitVersionId,
                          { fromConflict: true, preview: startMergeReady })
                        : keepChangesAfterClose())}
                      type="button"
                    >
                      {conflict.kind === "slot" ? t("editor.startOfferMerge") : t("editor.keepUnsavedChanges")}
                    </button>
                    <button className="inline-action" disabled={isSaving || resolvingClosed} onClick={() => void discardChangesAfterClose()} type="button">
                      {t("editor.discardUnsavedChangesAction")}
                    </button>
                  </>
                ) : (
                  <button
                    aria-label={t("editor.conflictBannerReloadLatest", {
                      defaultValue: "Reload latest",
                    })}
                    aria-describedby={reloadDiscardWarning ? reloadDiscardWarningId : undefined}
                    className="inline-action"
                    type="button"
                    onClick={() => void reloadLatest()}
                    disabled={isSaving}
                  >
                    {t("shell:actions.refresh")}
                  </button>
                )}
              </span>
            }
          >
            {conflict.kind === "merge"
              ? t("editor.conflictOverlap")
              : conflict.kind === "closed"
                ? t(`editor.draftClosed.${conflict.reason ?? "other"}`)
                : conflict.kind === "slot"
                ? <>{t("editor.startSlotTaken")}{startMergeView}</>
                : t("editor.conflictBannerMessage", {
                    defaultValue: "Someone else updated this page. A newer version is available.",
                  })}
            {reloadDiscardWarning && conflict.kind !== "closed" && conflict.kind !== "slot"
              ? <div id={reloadDiscardWarningId}>{reloadDiscardWarning}</div>
              : null}
          </StatusBanner>
        ) : null}
        <div className="editor-page-header">
          <div className="editor-title-row">
            {titleField}
            {compactChrome ? null : (
            <>
            <button
              aria-label={t("editor.formatDocumentAria", { defaultValue: "Format document" })}
              className="editor-format-button icon-button"
              disabled={formatting || isSaving}
              onClick={handleFormatNow}
              title={t("editor.formatDocumentTitle", {
                defaultValue: "Format (normalize Markdown)",
              })}
              type="button"
            >
              <Wand2 size={16} aria-hidden="true" />
            </button>
            <button
              aria-controls={propertiesOpen ? propertiesPopoverId : undefined}
              aria-expanded={propertiesOpen}
              aria-label={t("editor.pageProperties", { defaultValue: "Page properties" })}
              className="editor-properties-button icon-button"
              onClick={() => setPropertiesOpen((current) => !current)}
              ref={propertiesButtonRef}
              title={t("editor.pageProperties", { defaultValue: "Page properties" })}
              type="button"
            >
              <Settings2 size={16} aria-hidden="true" />
            </button>
            </>
            )}
          </div>
          {titleValidationMessage ? (
            <p className="field-error editor-title-validation" id="editor-title-validation">
              {titleValidationMessage}
            </p>
          ) : null}
          {propertiesOpen ? (
            <div
              aria-labelledby={propertiesPopoverTitleId}
              className="editor-properties-popover"
              id={propertiesPopoverId}
              ref={propertiesPopoverRef}
              role="region"
              style={{
                left: propertiesPopoverPosition?.left ?? 0,
                top: propertiesPopoverPosition?.top ?? 0,
                visibility: propertiesPopoverPosition ? undefined : "hidden",
              }}
            >
              <header className="editor-properties-popover-header">
                <span id={propertiesPopoverTitleId}>
                  {t("editor.pageProperties", { defaultValue: "Page properties" })}
                </span>
                <button
                  aria-label={t("editor.closePropertiesAria", { defaultValue: "Close properties" })}
                  className="icon-button"
                  onClick={() => {
                    setPropertiesOpen(false);
                    propertiesButtonRef.current?.focus();
                  }}
                  type="button"
                >
                  <X size={14} aria-hidden="true" />
                </button>
              </header>
              <div className="editor-properties-popover-body">
              <FormField
                htmlFor="editor-tags"
                label={t("editor.tagsAria", { defaultValue: "Tags" })}
              >
                <ChipInput
                  ariaLabel={t("editor.tagsAria", { defaultValue: "Tags" })}
                  id="editor-tags"
                  truncateItems={false}
                  maxItems={32}
                  onItemTooLong={() => setStatus(inputTextError("x".repeat(49), 48))}
                  onChange={updateTags}
                  onQueryChange={setTagQuery}
                  placeholder={t("editor.tagPlaceholder", { defaultValue: "+ Tag" })}
                  suggestions={tagSuggestions}
                  value={normalizedTags}
                />
              </FormField>
              {mode === "create" || hasPersistedPage ? (
                <FormField label={t("editor.destinationLabel", { defaultValue: "Destination" })}>
                  <TreePickerDropdown
                    ariaLabel={t("editor.destinationLabel", { defaultValue: "Destination" })}
                    disabled={
                      destinationOptions.length === 0 ||
                      isSaving ||
                      (mode === "create" && hasPersistedPage)
                    }
                    emptyLabel={t("editor.destinationEmptyLabel", {
                      defaultValue: "Context / Inbox",
                    })}
                    nodes={destinationOptions}
                    onMenuElementChange={setPropertiesDestinationMenu}
                    selectedId={destinationNodeId}
                    onChange={updateDestination}
                  />
                </FormField>
              ) : null}
              <FormField
                hint={t(`editor.pageTypes.${pageType}.description`)}
                hintId="editor-page-type-hint"
                htmlFor="editor-page-type"
                label={t("editor.pageType", { defaultValue: "Page type" })}
              >
                {(ids) => (
                  <select
                    aria-describedby={ids.hintId}
                    disabled={isSaving}
                    id="editor-page-type"
                    onChange={(event) => updatePageType(event.target.value as PageType)}
                    value={pageType}
                  >
                    {PAGE_TYPE_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {t(`editor.pageTypes.${option.value}.label`, {
                          defaultValue: option.label,
                        })}
                      </option>
                    ))}
                  </select>
                )}
              </FormField>
              <AdvancedSection
                label={`${t("editor.advancedSettingsLabel", { defaultValue: "Advanced settings" })}${aliasValidationMessage || aliasItemError ? ` — ${t("editor.hasErrors", { defaultValue: "Has errors" })}` : ""}`}
                open={showAdvancedProperties}
                onOpenChange={setShowAdvancedProperties}
              >
                <FormField
                  error={aliasValidationMessage ?? aliasItemError}
                  errorId="aliases-error"
                  hint={t("editor.aliasesHint", {
                    defaultValue: "Alternate page names used by search and wikilinks.",
                  })}
                  label={t("editor.aliasesLabel", { defaultValue: "Aliases" })}
                >
                  {(ids) => (
                    <ChipInput
                      ariaDescribedBy={joinIds(ids.hintId, ids.errorId)}
                      ariaInvalid={Boolean(aliasValidationMessage ?? aliasItemError)}
                      ariaLabel={t("editor.aliasesLabel", { defaultValue: "Aliases" })}
                      id="editor-aliases"
                      maxItemLength={80}
                      maxItems={32}
                      onChange={updateAliases}
                      onItemTooLong={(alias) => setAliasItemError(t(
                        "editor.aliasTooLong",
                        {
                          alias,
                          count: 80,
                          defaultValue: "\"{{alias}}\" is too long. Each alias can be at most {{count}} characters.",
                        },
                      ))}
                      onQueryChange={() => setAliasItemError(null)}
                      placeholder={t("editor.aliasesPlaceholder", {
                        defaultValue: "launch plan, release brief",
                      })}
                      stripLeadingHash={false}
                      truncateItems={false}
                      value={normalizedAliases}
                    />
                  )}
                </FormField>
                <FormField
                  className="editor-property-grid-wide"
                  hint={t("editor.slugHint", {
                    defaultValue: "URL identifier generated from the title.",
                  })}
                  htmlFor="editor-slug"
                  label={t("editor.slugLabel", { defaultValue: "Slug" })}
                >
                  <input
                    aria-label={t("editor.slugLabel", { defaultValue: "Slug" })}
                    id="editor-slug"
                    value={pageSlug}
                    disabled={mode === "edit" || isSaving || hasPersistedPage}
                    onChange={(event) => updateSlug(event.target.value)}
                    placeholder={t("editor.slugPlaceholder", {
                      defaultValue: "auto-derived-from-title",
                    })}
                  />
                </FormField>
              </AdvancedSection>
              </div>
            </div>
          ) : null}
        </div>
        <div
          className="editor-command-bar editor-command-bar-primary"
          aria-label={t("editor.editorControlsAria", { defaultValue: "Editor controls" })}
        >
          <input
            aria-hidden="true"
            className="visually-hidden"
            disabled={mediaUploadCapabilityState !== "ready"}
            multiple
            accept={contextMediaInputAccept}
            onChange={handleImageFileInput}
            ref={imageFileInputRef}
            tabIndex={-1}
            type="file"
          />
          {compactChrome ? referencesControl : null}
          {compactChrome ? null : editorModeTabs}
          {!compactChrome && activeEditorMode === "split" ? (
            <button
              aria-pressed={linkedScrolling}
              className={`compact-button editor-linked-scroll-toggle ${linkedScrolling ? "active" : ""}`}
              onClick={() => setLinkedScrolling((current) => !current)}
              type="button"
            >
              {t("editor.linkedScrolling", { defaultValue: "Linked scrolling" })}
            </button>
          ) : null}
          {compactChrome ? null : (
          <div className="editor-command-cluster editor-command-cluster-trailing">
            <div className="editor-command-actions">
              {referencesControl}
            <button
              aria-label={focusModeLabel}
              aria-pressed={focusMode}
              className={`icon-button editor-focus-toggle ${focusMode ? "active" : ""}`}
              onClick={() => { setReferencesOpen(false); setFocusMode((current) => !current); }}
              title={focusModeLabel}
              type="button"
            >
              {focusMode ? (
                <Minimize2 size={16} aria-hidden="true" />
              ) : (
                <Maximize2 size={16} aria-hidden="true" />
              )}
            </button>
            <button
              aria-label={t("editor.keyboardShortcutsAria", { defaultValue: "Keyboard shortcuts" })}
              className="icon-button"
              onClick={() => setShortcutHelpOpen(true)}
              title={t("editor.keyboardShortcutsTitle", { defaultValue: "Keyboard shortcuts (?)" })}
              type="button"
            >
              <Keyboard size={16} aria-hidden="true" />
            </button>
            {page ? (
              <button
                aria-haspopup="dialog"
                aria-label={t("editor.managePageMedia", { defaultValue: "Manage page media" })}
                className="icon-button"
                onClick={() => setMediaManagerOpen(true)}
                title={t("editor.managePageMedia", { defaultValue: "Manage page media" })}
                type="button"
              >
                <Images size={16} aria-hidden="true" />
              </button>
            ) : null}
            </div>
          </div>
          )}
          {compactChrome ? null : editorActionBar}
        </div>
        {focusMode ? (
          <div className="editor-focus-meta">
            {renderSyncPill(false)}
            <EditorPublicationActions
              canRequestReview={Boolean(canRequestReview)}
              onRequestReview={() => void requestReview()}
              canPublish={canPublishFromEditor}
              canSave={canSaveDraft}
              saveDisabledReason={saveBlockedReason}
              saving={draftSaving}
              onPublish={() => void save({ publish: true })}
              onSave={() => void save({ publish: false })}
              publishLabel={editorPublishLabel}
              webPublished={Boolean(page?.is_public)}
            />
            <span className="meta-line">
              {editorMeta(page, hasUnsavedChanges, t, savedJustNow)}
            </span>
            {closeEditorButton}
          </div>
        ) : null}
        {blockMenuOpen ? (
          <BlockMenu
            entries={filteredBlockEntries}
            highlightedIndex={highlightedBlockIndex}
            onChoose={insertBlock}
            onHighlight={setHighlightedBlockIndex}
            onKeyDown={handleBlockMenuKeyDown}
            onQueryChange={setBlockMenuQuery}
            menuRef={blockMenuRef}
            position={blockMenuPosition}
            query={blockMenuQuery}
            searchRef={blockMenuSearchRef}
          />
        ) : null}
        {emojiPicker ? (
          <EmojiPicker
            onClose={() => closeEmojiPicker({ restoreFocus: true })}
            onSelect={insertEmoji}
            style={{ left: emojiPicker.left, top: emojiPicker.top }}
          />
        ) : null}
        {shortcutHelpOpen ? (
          <KeyboardShortcutsModal
            groups={shortcutGroups}
            onClose={() => setShortcutHelpOpen(false)}
          />
        ) : null}
        {mediaManagerOpen && page ? (
          <ContextMediaManagerDialog
            onClose={() => setMediaManagerOpen(false)}
            pageId={page.id}
            workspaceId={page.workspace_id}
          />
        ) : null}
        {merge.dialog}
        {fencePublishPrompt ? (
          <Dialog
            className="fence-publish-dialog"
            labelledBy="fence-publish-dialog-title"
            onClose={() => setFencePublishPrompt(null)}
            title={t("editor.fencePublishTitle", {
              defaultValue: "Check the code fence before publishing",
            })}
          >
            <section className="dialog-form">
              <p className="dialog-description">{fencePublishPrompt.message}</p>
              <p>
                {t("editor.fencePublishDescription", {
                  defaultValue:
                    "You can add the matching closing fence to your editor, publish the draft as written, or cancel.",
                })}
              </p>
              <div className="dialog-actions">
                <button
                  className="icon-button text-button"
                  onClick={() => setFencePublishPrompt(null)}
                  type="button"
                >
                  {t("editor.fencePublishCancel", { defaultValue: "Cancel" })}
                </button>
                <button
                  className="icon-button text-button warning"
                  onClick={publishDespiteFenceFinding}
                  type="button"
                >
                  {t("editor.fencePublishAnyway", {
                    defaultValue: "Publish anyway",
                  })}
                </button>
                <button
                  className="icon-button primary"
                  onClick={closeFenceAndPublish}
                  type="button"
                >
                  {t("editor.fenceCloseAndPublish", {
                    defaultValue: "Close the fence and publish",
                  })}
                </button>
              </div>
            </section>
          </Dialog>
        ) : null}
        {suggestLinkPageId && workspaceId && page && pageLoadState === "ready" ? (
          <RelatedLinkSuggestion
            key={`${page.id}:${suggestLinkPageId}`}
            initialLinkTargets={page.link_targets}
            relatedPageId={suggestLinkPageId}
            workspaceId={workspaceId}
          />
        ) : null}
        <div
          className="editor-grid"
          data-layout={editorLayout}
          ref={editorGridRef}
          style={{
            "--editor-split-end": `${100 - splitPercent}fr`,
            "--editor-split-start": `${splitPercent}fr`,
          } as CSSProperties}
        >
          <div
            aria-hidden={showSourcePane ? undefined : "true"}
            aria-labelledby={
              activeEditorMode === "split" ? "page-editor-split-tab" : "page-editor-source-tab"
            }
            className="source-pane"
            hidden={!showSourcePane}
            id="page-editor-source-panel"
            inert={showSourcePane ? undefined : true}
            role="tabpanel"
          >
              {inlineToolbar.visible ? (
                <InlineToolbar
                  commandStates={activeCommandStates}
                  left={inlineToolbar.left}
                  onCommand={(commandId) => executeEditorCommand(commandId)}
                  top={inlineToolbar.top}
                />
              ) : null}
              {linkDialog ? (
                <LinkPopover
                  state={linkDialog}
                  surfaceRef={linkPopoverRef}
                  textRef={linkTextInputRef}
                  urlRef={linkUrlInputRef}
                  onCancel={() => closeLinkDialog({ restoreFocus: true })}
                  onChange={updateLinkDialog}
                  onSubmit={insertLink}
                />
              ) : null}
              {commentPreview ? (
                <CommentPreviewPopover
                  canCreate={Boolean(page) && !hasUnsavedChanges}
                  isSubmitting={commentSubmitting}
                  noteRef={commentNoteRef}
                  onCancel={() => closeCommentPreview({ restoreFocus: true })}
                  onCreate={createInlineComment}
                  onNoteChange={updateCommentNote}
                  state={commentPreview}
                />
              ) : null}
              {aiInline ? (
                <AiInlinePopover
                  state={aiInline}
                  onCancel={() => closeAiInlineEdit({ restoreFocus: true })}
                  onKeyDown={handleAiInlineKeyDown}
                />
              ) : null}
              {fenceFinding ? (
                <p className="editor-fence-hint" role="status">
                  {t("editor.unclosedFenceHint", {
                    defaultValue:
                      "Unclosed code fence at line {{line}}. You can keep editing; publishing will ask what to do.",
                    line: fenceFinding.line,
                  })}
                </p>
              ) : null}
              <MarkdownSourceEditor
                value={body}
                ariaLabel={bodyAriaLabel}
                extensions={extensions}
                keyBindings={keyBindings}
                onChange={updateAuthoredBody}
                onCreateEditor={(view) => {
                  editorViewRef.current = view;
                }}
                placeholder={t("editor.bodyPlaceholder", {
                  defaultValue: "Start typing… (Press / for blocks)",
                })}
              />
          </div>
          {activeEditorMode === "split" ? (
            // This ARIA separator is deliberately keyboard-focusable and draggable.
            // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions, jsx-a11y/no-noninteractive-tabindex
            <div tabIndex={0}
              aria-controls="page-editor-source-panel page-editor-reading-panel"
              aria-label={t("editor.splitSeparator", { defaultValue: "Resize editor panes" })}
              aria-orientation={stackedSplitViewport ? "horizontal" : "vertical"}
              aria-valuemax={60}
              aria-valuemin={40}
              aria-valuenow={Math.round(splitPercent)}
              aria-valuetext={t("editor.splitRatio", {
                defaultValue: "Source pane {{percent}} percent",
                percent: Math.round(splitPercent),
              })}
              className="editor-split-separator"
              onKeyDown={handleSplitSeparatorKeyDown}
              onLostPointerCapture={(event) => {
                if (splitPointerIdRef.current === event.pointerId) {
                  splitPointerIdRef.current = null;
                }
              }}
              onPointerCancel={finishSplitPointer}
              onPointerDown={(event) => {
                splitPointerIdRef.current = event.pointerId;
                if (typeof event.currentTarget.setPointerCapture === "function") {
                  event.currentTarget.setPointerCapture(event.pointerId);
                }
                resizeSplitFromPointer(event.clientX, event.clientY);
              }}
              onPointerMove={(event) => {
                if (splitPointerIdRef.current === event.pointerId) {
                  resizeSplitFromPointer(event.clientX, event.clientY);
                }
              }}
              onPointerUp={finishSplitPointer}
              ref={splitSeparatorRef}
              role="separator"
            >
              <span aria-hidden="true" />
            </div>
          ) : null}
          {showPreviewPane ? (
            <div
              aria-labelledby={
                activeEditorMode === "split" ? "page-editor-split-tab" : "page-editor-reading-tab"
              }
              className="preview-pane"
              id="page-editor-reading-panel"
              ref={previewPaneRef}
              role="tabpanel"
              tabIndex={0}
            >
              <MarkdownView
                body={body}
                references={editorReferences}
                referenceOffsets="utf16"
                checkingLinkLocators={previewLinks.checking}
                onLinksToCheck={reportPreviewLinks}
                linkTargets={previewLinkTargets}
                resolveContextMediaAsset={resolveContextMediaAsset}
                sourceLineNumbers
                stripLeadingHeading={title}
                wikilinkPages={pages}
                workspaceId={workspaceId}
                allowWorkspaceNavigationLinks
              />
            </div>
          ) : null}
        </div>
        {compactChrome ? editorActionBar : null}
        {referencePickerMode && referencePickerScopeRef.current === referenceCacheScope && workspaceId ? <ReferencePicker key={referenceCacheScope} workspaceId={workspaceId} busy={referenceBusy} mode={referencePickerMode === "inline" ? "inline" : "metadata"} references={editorReferences} initialQuery={referenceQuery}
          onClose={() => { setReferencePickerMode(null); referenceRangeRef.current = null; }}
          onSelect={(choice: ReferenceChoice, action: ReferenceAction) => {
            if (referencePickerScopeRef.current !== referenceCacheScopeRef.current) return;
            if (action === "metadata") { void mutateReferences(choice, "add"); return; }
            insertReference(choice);
            // A note belongs to the registration; the inline marker cannot hold it.
            if (choice.note) void mutateReferences(choice, "add");
          }} /> : null}
      </section>
    </div>
  );
}

function ToolbarButton({
  active,
  children,
  label,
  onClick,
}: {
  active?: EditorCommandState;
  children: ReactNode;
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      aria-label={label}
      aria-pressed={
        active === undefined
          ? undefined
          : active === "mixed"
            ? "mixed"
            : active === "active"
      }
      className={`editor-toolbar-button ${active && active !== "inactive" ? "active" : ""}`.trim()}
      onClick={onClick}
      title={label}
      type="button"
    >
      {children}
    </button>
  );
}

/** The fields of a server draft the editor shows: a saved page or a merge result. */
type ServerDraft = {
  id: string;
  slug: string;
  body_md: string;
  title: string;
  page_type: string;
  tags?: string[] | null;
  aliases?: string[] | null;
  /** The draft's recorded placement: null is Context / Inbox; absent is none recorded. */
  placement_parent_node_id?: string | null;
};
type EditorContent = { draft: DraftSnapshot; metadata: PageMetadata };

function serverDraftOf(page: PagePayload): ServerDraft {
  const metadata = page.page_metadata ?? {};
  const placement = metadata.placement_parent_node_id;
  return {
    ...page,
    placement_parent_node_id: "placement_parent_node_id" in metadata
      ? typeof placement === "string" ? placement : null
      : undefined,
  };
}

/**
 * The editor's content for a server draft. A recorded placement wins; null
 * (Context / Inbox) is the default destination, named by its node because a
 * save reads a null destination as "unchanged". A draft that records none
 * stays where the tree has it, otherwise at the default destination.
 */
function editorContentOf(server: ServerDraft, nodes: TreeNodePayload[]): EditorContent {
  const parsed = parsePageDocument(server.body_md, {
    aliases: server.aliases ?? [],
    tags: server.tags ?? [],
    type: server.page_type as PageType,
  });
  const metadata = metadataFromPagePayload(parsed.metadata, server);
  const destinationNodeId = server.placement_parent_node_id !== undefined
    ? server.placement_parent_node_id ?? chooseDefaultDestination(nodes)
    : nodes.find((node) => node.target_id === server.id)?.parent_id ?? chooseDefaultDestination(nodes);
  return {
    metadata,
    draft: {
      aliases: metadata.aliases,
      body: parsed.body,
      destinationNodeId,
      icon: metadata.icon,
      pageType: metadata.type,
      slug: server.slug,
      tags: metadata.tags,
      title: server.title,
    },
  };
}

function metadataFromPagePayload(metadata: PageMetadata, page: Pick<ServerDraft, "page_type" | "tags" | "aliases">): PageMetadata {
  return {
    ...metadata,
    aliases: normalizeAliases(page.aliases ?? []),
    tags: normalizeTags(page.tags ?? []),
    type: supportedPageType(page.page_type) ?? metadata.type,
  };
}

function supportedPageType(value: string): PageType | null {
  return PAGE_TYPE_OPTIONS.some((option) => option.value === value) ? (value as PageType) : null;
}

function InlineToolbar({
  commandStates,
  left,
  onCommand,
  top,
}: {
  commandStates: ActiveCommandState;
  left: number;
  onCommand: (commandId: EditorCommandId) => void;
  top: number;
}) {
  const { t } = useTranslation("pages");
  const commands = (EDITOR_COMMANDS as readonly EditorCommand[]).filter(
    (command) => command.surfaces.includes("floating-toolbar"),
  );
  return (
    <div
      aria-label={t("editor.selectionToolbarAria", {
        defaultValue: "Selection formatting toolbar",
      })}
      className="editor-inline-toolbar"
      role="toolbar"
      style={{ left, top }}
    >
      {commands.map((command) => (
        <ToolbarButton
          active={commandStates[command.id]}
          key={command.id}
          label={t(command.labelKey, { defaultValue: command.fallbackLabel })}
          onClick={() => onCommand(command.id)}
        >
          <EditorCommandGlyph commandId={command.id} />
        </ToolbarButton>
      ))}
    </div>
  );
}

function EditorCommandGlyph({ commandId }: { commandId: EditorCommandId }) {
  if (commandId === "bold") return <Bold size={15} aria-hidden="true" />;
  if (commandId === "italic") return <Italic size={15} aria-hidden="true" />;
  if (commandId === "strikethrough") {
    return <Strikethrough size={15} aria-hidden="true" />;
  }
  if (commandId === "inline-code") return <Code size={15} aria-hidden="true" />;
  if (commandId === "link") return <Link2 size={15} aria-hidden="true" />;
  if (commandId === "wikilink") return <Brackets size={15} aria-hidden="true" />;
  if (commandId === "citation") return <AtSign size={15} aria-hidden="true" />;
  if (commandId === "comment") {
    return <MessageSquarePlus size={15} aria-hidden="true" />;
  }
  return <span aria-hidden="true">•</span>;
}

function LinkPopover({
  onCancel,
  onChange,
  onSubmit,
  state,
  surfaceRef,
  textRef,
  urlRef,
}: {
  onCancel: () => void;
  onChange: (patch: Partial<Pick<LinkDialogState, "text" | "url">>) => void;
  onSubmit: (event: ReactFormEvent) => void;
  state: LinkDialogState;
  surfaceRef: RefObject<HTMLFormElement | null>;
  textRef: RefObject<HTMLInputElement | null>;
  urlRef: RefObject<HTMLInputElement | null>;
}) {
  const { t } = useTranslation("pages");
  return (
    <form
      aria-label={t("editor.insertLinkAria", { defaultValue: "Insert link" })}
      className="editor-link-popover"
      onSubmit={onSubmit}
      ref={surfaceRef}
      role="dialog"
      style={{ left: state.left, top: state.top }}
    >
      <div className="editor-link-header">
        <div>
          <p className="eyebrow">{t("editor.linkEyebrow", { defaultValue: "Link" })}</p>
          <h3>{t("editor.insertLinkAria", { defaultValue: "Insert link" })}</h3>
        </div>
        <button
          aria-label={t("editor.cancelLinkAria", { defaultValue: "Cancel link insertion" })}
          onClick={onCancel}
          type="button"
        >
          <X size={15} aria-hidden="true" />
        </button>
      </div>
      <label className="editor-link-field">
        {t("editor.linkTextLabel", { defaultValue: "Text" })}
        <input
          onChange={(event) => onChange({ text: event.target.value })}
          placeholder={t("editor.linkTextPlaceholder", { defaultValue: "Link text" })}
          ref={textRef}
          type="text"
          value={state.text}
        />
      </label>
      <label className="editor-link-field">
        {t("editor.linkUrlLabel", { defaultValue: "URL" })}
        <input
          onChange={(event) => onChange({ url: event.target.value })}
          inputMode="url"
          placeholder="https://example.com"
          ref={urlRef}
          type="text"
          value={state.url}
        />
      </label>
      <div className="editor-link-actions">
        <button onClick={onCancel} type="button">
          {t("editor.fencePublishCancel", { defaultValue: "Cancel" })}
        </button>
        <button className="primary-button" disabled={!normalizeLinkDestination(state.url)} type="submit">
          {t("editor.linkInsertSubmit", { defaultValue: "Insert" })}
        </button>
      </div>
    </form>
  );
}

function CommentPreviewPopover({
  canCreate,
  isSubmitting,
  noteRef,
  onCancel,
  onCreate,
  onNoteChange,
  state,
}: {
  canCreate: boolean;
  isSubmitting: boolean;
  noteRef: RefObject<HTMLTextAreaElement | null>;
  onCancel: () => void;
  onCreate: () => void;
  onNoteChange: (note: string) => void;
  state: CommentPreviewState;
}) {
  const { t } = useTranslation("pages");
  const readyToCreate = canCreate && state.note.trim().length > 0 && !inputTextError(state.note, 5000, false) && !isSubmitting;
  return (
    <section
      aria-label={t("editor.commentPreviewAria", { defaultValue: "Comment preview" })}
      className="editor-comment-popover"
      role="dialog"
      style={{ left: state.left, top: state.top }}
    >
      <header className="editor-comment-header">
        <div>
          <p className="eyebrow">{t("editor.commentEyebrow", { defaultValue: "Comment" })}</p>
          <h3>{t("editor.commentPrepareTitle", { defaultValue: "Prepare inline comment" })}</h3>
        </div>
        <button
          aria-label={t("editor.closeCommentPreviewAria", { defaultValue: "Close comment preview" })}
          onClick={onCancel}
          type="button"
        >
          <X size={15} aria-hidden="true" />
        </button>
      </header>
      <div
        className="editor-comment-selection"
        aria-label={t("editor.selectedTextAria", { defaultValue: "Selected text" })}
      >
        {state.selectedText}
      </div>
      <label className="editor-comment-field">
        {t("editor.commentNoteLabel", { defaultValue: "Note" })}
        <textarea
          onChange={(event) => onNoteChange(event.target.value)}
          placeholder={t("editor.commentNotePlaceholder", {
            defaultValue: "Write a comment for this selection",
          })}
          ref={noteRef}
          rows={3}
          {...textInputLimit(5000, false)}
          value={state.note}
        />
      </label>
      <div className="editor-comment-status" role="status">
        {canCreate
          ? t("editor.commentAnchoredHint", {
              defaultValue: "Anchored to the current saved page version.",
            })
          : t("editor.commentSaveFirstHint", {
              defaultValue: "Save the page before creating an anchored comment.",
            })}
      </div>
      <div className="editor-comment-actions">
        <button onClick={onCancel} type="button">
          {t("editor.fencePublishCancel", { defaultValue: "Cancel" })}
        </button>
        <button
          className="primary-button"
          disabled={!readyToCreate}
          onClick={onCreate}
          type="button"
        >
          {isSubmitting
            ? t("editor.commentCreating", { defaultValue: "Creating…" })
            : t("editor.commentCreate", { defaultValue: "Create" })}
        </button>
      </div>
    </section>
  );
}

function AiInlinePopover({
  onCancel,
  onKeyDown,
  state,
}: {
  onCancel: () => void;
  onKeyDown: (event: ReactKeyboardEvent) => void;
  state: AiInlineState;
}) {
  const { t } = useTranslation("pages");
  return (
    // The dialog owns Escape handling while its buttons remain the tab stops.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
    <section
      aria-label={t("editor.aiInlineUnavailableAria", {
        defaultValue: "AI inline edit unavailable",
      })}
      className="editor-ai-popover"
      onKeyDown={onKeyDown}
      role="dialog"
      style={{ left: state.left, top: state.top }}
      tabIndex={-1}
    >
      <header className="editor-ai-header">
        <div>
          <p className="eyebrow">{t("editor.aiInlineEyebrow", { defaultValue: "AI inline edit" })}</p>
          <h3>{t("editor.aiInlineComingSoon", { defaultValue: "Coming in Sprint 9" })}</h3>
        </div>
        <button
          aria-label={t("editor.closeAiInlineAria", { defaultValue: "Close AI inline edit" })}
          className="icon-button"
          onClick={onCancel}
          type="button"
        >
          <X size={16} aria-hidden="true" />
        </button>
      </header>
      <div
        className="editor-ai-selection"
        aria-label={t("editor.selectedTextAria", { defaultValue: "Selected text" })}
      >
        {state.selectedText}
      </div>
      <div className="editor-ai-status" role="status">
        {t("editor.aiInlineDisabledStatus", {
          defaultValue: "AI rewrite controls are disabled in this build.",
        })}
      </div>
    </section>
  );
}

function BlockMenu({
  entries,
  highlightedIndex,
  menuRef,
  onChoose,
  onHighlight,
  onKeyDown,
  onQueryChange,
  position,
  query,
  searchRef,
}: {
  entries: BlockMenuEntry[];
  highlightedIndex: number;
  menuRef: RefObject<HTMLDivElement | null>;
  onChoose: (entry: BlockMenuEntry) => void;
  onHighlight: (index: number) => void;
  onKeyDown: (event: ReactKeyboardEvent) => void;
  onQueryChange: (query: string) => void;
  position: FloatingPosition | null;
  query: string;
  searchRef: RefObject<HTMLInputElement | null>;
}) {
  const { t } = useTranslation("pages");
  const generatedListboxId = useId();
  const listboxId = `page-editor-block-menu-${generatedListboxId.replace(/:/g, "")}`;
  const highlightedEntry = entries[highlightedIndex];
  const activeOptionId = highlightedEntry
    ? `${listboxId}-option-${highlightedEntry.id}`
    : undefined;
  return (
    // The dialog delegates arrow/Escape handling to its search/listbox model.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
    <div
      aria-label={t("editor.insertBlockAria", { defaultValue: "Insert block" })}
      className="editor-block-menu"
      onKeyDown={onKeyDown}
      ref={menuRef}
      role="dialog"
      style={position ? { left: position.left, top: position.top } : undefined}
      tabIndex={-1}
    >
      <input
        aria-activedescendant={activeOptionId}
        aria-autocomplete="list"
        aria-controls={listboxId}
        aria-expanded="true"
        aria-label={t("editor.filterBlocksAria", { defaultValue: "Filter block commands" })}
        className="editor-block-menu-search"
        onChange={(event) => onQueryChange(event.target.value)}
        placeholder={t("editor.searchBlocksPlaceholder", { defaultValue: "Search blocks" })}
        ref={searchRef}
        role="combobox"
        value={query}
      />
      <div className="editor-block-menu-list" id={listboxId} role="listbox">
        {entries.length === 0 ? (
          <div className="editor-block-menu-empty">
            {t("editor.noMatchingBlocks", { defaultValue: "No matching blocks" })}
          </div>
        ) : (
          BLOCK_MENU_GROUPS.map((group) => {
            const groupEntries = entries.filter((entry) => entry.group === group);
            if (groupEntries.length === 0) {
              return null;
            }
            return (
              <div
                aria-label={t(`blocks.groups.${group}`, {
                  defaultValue: BLOCK_MENU_GROUP_LABELS[group],
                })}
                className="editor-block-menu-group"
                key={group}
                role="group"
              >
                <p aria-hidden="true" className="eyebrow">
                  {t(`blocks.groups.${group}`, { defaultValue: BLOCK_MENU_GROUP_LABELS[group] })}
                </p>
                {groupEntries.map((entry) => {
                  const index = entries.indexOf(entry);
                  const active = index === highlightedIndex;
                  return (
                    <button
                      aria-selected={active}
                      className={`editor-block-menu-item ${active ? "active" : ""}`}
                      data-command-id={entry.commandId}
                      id={`${listboxId}-option-${entry.id}`}
                      key={entry.id}
                      onClick={() => onChoose(entry)}
                      onMouseEnter={() => onHighlight(index)}
                      role="option"
                      type="button"
                    >
                      <span>{t(entry.labelKey, { defaultValue: entry.label })}</span>
                    </button>
                  );
                })}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}

function ContextImageUploadStatusRegion({
  batches,
  entries,
  onCancel,
  onCancelAll,
  onRemove,
  onRetry,
  onRetryFailed,
}: {
  batches: MediaUploadCoordinatorState[];
  entries: ContextImageUploadEntry[];
  onCancel: (marker: string) => void;
  onCancelAll: () => void;
  onRemove: (marker: string) => void;
  onRetry: (marker: string) => void;
  onRetryFailed: () => void;
}) {
  const { t } = useTranslation("pages");
  if (entries.length === 0 && batches.length === 0) {
    return null;
  }
  const summary = summarizeMediaUploadBatches(batches);
  const policyBlockedMarkers = new Set(
    batches
      .filter((batch) =>
        batch.policyRefreshRequired || Boolean(batch.policyRejectionMessage))
      .flatMap((batch) => batch.stalePolicyItemIds),
  );
  const hasPending = entries.some(
    (entry) => entry.status === "queued" || entry.status === "uploading" ||
      entry.status === "cancelling",
  );
  const hasRetryable = entries.some(
    (entry) => entry.insertionSlotAvailable !== false &&
      (entry.status === "failed" || entry.status === "cancelled" ||
        entry.status === "outcome-unknown"),
  );
  const hasFailed = entries.some(
    (entry) => entry.status === "failed" &&
      entry.insertionSlotAvailable !== false &&
      !policyBlockedMarkers.has(entry.marker),
  );
  const rejectionCodes = new Map(
    batches.flatMap((batch) =>
      batch.items.flatMap((item) =>
        item.rejectionCode ? [[item.id, item.rejectionCode] as const] : [],
      ),
    ),
  );
  const totalBytesLabel = formatUploadProgressBytes(summary.totalBytes);
  const aggregateLabel = summary.aggregateProgress.kind === "indeterminate"
    ? t("editor.imageUploadAggregateIndeterminate", {
        bytes: totalBytesLabel,
        defaultValue: "{{succeeded}} of {{total}} files finished ({{bytes}} total). Transfer progress is indeterminate.",
        succeeded: summary.succeededCount,
        total: summary.totalCount,
      })
    : summary.aggregateProgress.kind === "bytes"
      ? t("editor.imageUploadAggregateBytes", {
          defaultValue: "{{loaded}} of {{bytes}} uploaded across {{total}} files.",
          loaded: formatUploadProgressBytes(summary.aggregateProgress.loaded),
          bytes: formatUploadProgressBytes(summary.aggregateProgress.total),
          total: summary.totalCount,
        })
      : t("editor.imageUploadAggregateQueued", {
          bytes: totalBytesLabel,
          defaultValue: "{{total}} files selected ({{bytes}} total); {{unresolved}} unresolved.",
          total: summary.totalCount,
          unresolved: summary.unresolvedCount,
        });
  const actionableSummary = summary.policyRefreshingBatchCount > 0
    ? t("editor.imageUploadActionPolicyRefreshing", {
        defaultValue: "Upload policy changed. Refreshing limits and checking the original batch.",
      })
    : summary.policyRefreshFailedBatchCount > 0
      ? t("editor.imageUploadActionPolicyRefreshFailed", {
          defaultValue: "Current upload limits could not be refreshed. Remove unresolved items or try inserting the files again later.",
        })
      : summary.policyRejectedBatchCount > 0
      ? t("editor.imageUploadActionPolicyRejected", {
          defaultValue: "The original batch no longer meets current limits. Remove unresolved items and choose the batch again.",
        })
      : summary.outcomeUnknownCount > 0
        ? t("editor.imageUploadActionOutcomeUnknown", {
            defaultValue: "Replay each outcome-unknown upload or remove it before saving.",
          })
        : summary.failedCount > 0
          ? t("editor.imageUploadActionFailed", {
              defaultValue: "Retry failed uploads or remove them before saving.",
            })
          : summary.rejectedCount > 0
            ? t("editor.imageUploadActionRejected", {
                defaultValue: "Some selected files were rejected. Choose files within the current limits.",
              })
            : null;
  return (
    <section
      aria-label={t("editor.imageUploadQueue", {
        defaultValue: "Image upload queue",
      })}
      aria-live="polite"
      aria-relevant="additions text"
      className="editor-upload-queue"
    >
      <p>{aggregateLabel}</p>
      {summary.aggregateProgress.kind === "indeterminate" ? (
        <progress
          aria-label={t("editor.imageUploadAggregateProgress", {
            defaultValue: "Aggregate upload progress",
          })}
        />
      ) : (
        <progress
          aria-label={t("editor.imageUploadAggregateProgress", {
            defaultValue: "Aggregate upload progress",
          })}
          max={Math.max(1, summary.aggregateProgress.kind === "bytes"
            ? summary.aggregateProgress.total
            : summary.totalBytes)}
          value={summary.aggregateProgress.kind === "bytes"
            ? summary.aggregateProgress.loaded
            : 0}
        />
      )}
      {actionableSummary ? <p>{actionableSummary}</p> : null}
      {hasPending || hasRetryable ? (
        <div className="banner-actions">
          {hasPending ? (
            <button
              className="text-button compact-button"
              type="button"
              onClick={onCancelAll}
            >
              {t("editor.imageUploadCancelAll", { defaultValue: "Cancel all" })}
            </button>
          ) : null}
          {hasFailed ? (
            <button
              className="text-button compact-button"
              type="button"
              onClick={onRetryFailed}
            >
              {t("editor.imageUploadRetryFailed", {
                defaultValue: "Retry failed",
              })}
            </button>
          ) : null}
        </div>
      ) : null}
      <ul>
        {entries.map((entry) => {
          const entryMessage = imageUploadEntryMessage(
            entry,
            rejectionCodes.get(entry.marker),
            t,
          );
          return (
            <li key={entry.marker}>
              <span className="editor-upload-name">{entry.name}</span>
              <span className="editor-upload-status" data-status={entry.status}>
                {t(`editor.imageUploadStatus.${entry.status}`, {
                  defaultValue: entry.status,
                })}
              </span>
              {entryMessage ? (
                <span className="editor-upload-message">{entryMessage}</span>
              ) : null}
              {entry.status === "queued" || entry.status === "uploading" ? (
                <button
                  aria-label={t("editor.imageUploadCancelAria", {
                    defaultValue: "Cancel upload for {{name}}",
                    name: entry.name,
                  })}
                  className="text-button compact-button"
                  type="button"
                  onClick={() => onCancel(entry.marker)}
                >
                  {t("editor.imageUploadCancel", { defaultValue: "Cancel" })}
                </button>
              ) : null}
              {(entry.status === "failed" || entry.status === "cancelled" ||
                entry.status === "outcome-unknown") &&
                entry.insertionSlotAvailable !== false &&
                !policyBlockedMarkers.has(entry.marker) ? (
                <button
                  aria-label={t("editor.imageUploadRetryAria", {
                    defaultValue: "Retry upload for {{name}}",
                    name: entry.name,
                  })}
                  className="text-button compact-button"
                  type="button"
                  onClick={() => onRetry(entry.marker)}
                >
                  {t("shell:actions.retry")}
                </button>
              ) : null}
              {entry.status === "failed" || entry.status === "cancelled" ||
                entry.status === "outcome-unknown" ? (
                <button
                  aria-label={t("editor.imageUploadRemoveAria", {
                    defaultValue: "Remove upload for {{name}}",
                    name: entry.name,
                  })}
                  className="text-button compact-button"
                  type="button"
                  onClick={() => onRemove(entry.marker)}
                >
                  {t("shell:actions.remove")}
                </button>
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function imageUploadEntryMessage(
  entry: ContextImageUploadEntry,
  rejectionCode: MediaUploadRejectionCode | undefined,
  t: TFunction<"pages">,
) {
  if (rejectionCode) {
    return imageUploadRejectionMessage(rejectionCode, t);
  }
  if (entry.insertionSlotAvailable === false) {
    return t("editor.imageUploadRetryMissing", {
      defaultValue: "The upload insertion slot was removed. Insert the image again.",
    });
  }
  return entry.status === "failed"
    ? t("editor.imageUploadRequestFailed", {
        defaultValue: "Request failed. Please try again.",
      })
    : null;
}

function imageUploadRejectionMessage(
  rejectionCode: MediaUploadRejectionCode,
  t: TFunction<"pages">,
) {
  switch (rejectionCode) {
    case "batch_bytes_exceeded":
      return t("editor.imageUploadRejection.batchBytesExceeded", {
        defaultValue: "The selected files exceed the current batch upload limit.",
      });
    case "batch_file_count_exceeded":
      return t("editor.imageUploadRejection.batchFileCountExceeded", {
        defaultValue: "Too many files were selected for one upload batch.",
      });
    case "empty_file":
      return t("editor.imageUploadRejection.emptyFile", {
        defaultValue: "Empty files cannot be uploaded.",
      });
    case "file_too_large":
      return t("editor.imageUploadRejection.fileTooLarge", {
        defaultValue: "This file exceeds the current upload limit.",
      });
    case "unsupported_media_type":
      return t("editor.imageUploadRejection.unsupportedMediaType", {
        defaultValue: "This file type is not supported.",
      });
    case "validation_failed":
      return t("editor.imageUploadRejection.validationFailed", {
        defaultValue: "This file did not pass upload validation.",
      });
  }
}

function formatUploadProgressBytes(bytes: number) {
  const safeBytes = Math.max(0, Math.trunc(bytes));
  if (safeBytes < 1024) return `${safeBytes} B`;
  const kibibytes = safeBytes / 1024;
  if (kibibytes < 1024) {
    return `${Number.isInteger(kibibytes) ? kibibytes : kibibytes.toFixed(1)} KiB`;
  }
  const mebibytes = kibibytes / 1024;
  return `${Number.isInteger(mebibytes) ? mebibytes : mebibytes.toFixed(1)} MiB`;
}

function SyncPill({
  state,
  publicationState,
  isReady,
  hasPersistedPage,
  lastSavedAt,
  now: _now,
  onRetry,
  blockedReason: _blockedReason = null,
  compact = false,
  startingFrom = null,
}: {
  state: SaveState;
  publicationState: PublicationState;
  isReady: boolean;
  hasPersistedPage: boolean;
  lastSavedAt: string | null;
  now: number;
  onRetry: () => void;
  blockedReason?: string | null;
  /** The compact top row may reduce the message to its icon, so every state has one. */
  compact?: boolean;
  /**
   * The finished version on screen (its number when it is the published one);
   * the first saved change starts a draft from it.
   */
  startingFrom?: { publishedVersionNo: number | null } | null;
}) {
  const { t } = useTranslation("pages");
  const savedJustNow = isRecentTimestamp(lastSavedAt, _now);
  const iconProps = { "aria-hidden": true, size: 15 } as const;
  const statusProps = {
    "aria-atomic": true,
    "aria-live": "polite" as const,
    role: "status",
  };
  if (!isReady) {
    return (
      <span className="sync-pill" {...statusProps}>
        {compact ? <Loader2 {...iconProps} /> : null}
        <span className="sync-pill-text">{t("editor.syncLoading")}</span>
      </span>
    );
  }
  if (state === "error") {
    return (
      <span className="sync-pill sync-pill-error" {...statusProps}>
        <button className="sync-pill-action" onClick={onRetry} type="button">
          {compact ? <AlertCircle {...iconProps} /> : null}
          <span className="sync-pill-text">
            {t("editor.syncPillError", {
              defaultValue: "Couldn't save or publish · Retry",
            })}
          </span>
        </button>
      </span>
    );
  }
  if (state === "conflict") {
    return (
      <span className="sync-pill sync-pill-conflict" {...statusProps}>
        {compact ? <AlertTriangle {...iconProps} /> : null}
        <span className="sync-pill-text">
          {t("editor.syncPillConflict", { defaultValue: "Out of date · Resolve" })}
        </span>
      </span>
    );
  }
  if (state === "saving") {
    return (
      <span className="sync-pill sync-pill-saving" {...statusProps}>
        {compact ? <Loader2 {...iconProps} /> : null}
        <span className="sync-pill-text">
          {t("editor.syncSavingDraft", { defaultValue: "Saving…" })}
        </span>
      </span>
    );
  }
  if (state === "saving_with_newer_edits") {
    return (
      <span className="sync-pill sync-pill-saving" {...statusProps}>
        {compact ? <Loader2 {...iconProps} /> : null}
        <span className="sync-pill-text">
          {t("editor.syncSavingWithNewerEdits", {
            defaultValue: "Saving · newer changes pending",
          })}
        </span>
      </span>
    );
  }
  if (state === "dirty") {
    return (
      <span className="sync-pill" {...statusProps}>
        {compact ? <Pencil {...iconProps} /> : null}
        <span className="sync-pill-text">
          {t("editor.syncPillEditing", { defaultValue: "Editing" })}
        </span>
      </span>
    );
  }
  if (state === "clean" && hasPersistedPage && startingFrom) {
    return (
      <span className="sync-pill" {...statusProps}>
        {compact ? <CircleDashed {...iconProps} /> : null}
        <span className="sync-pill-text">
          {startingFrom.publishedVersionNo != null
            ? t("editor.syncPillStartsFromPublished", { version: startingFrom.publishedVersionNo })
            : t("editor.syncPillStartsFromVersion")}
        </span>
      </span>
    );
  }
  if (state === "clean" && hasPersistedPage) {
    return (
      <span className="sync-pill sync-pill-saved" {...statusProps}>
        <CheckCircle2 size={compact ? 15 : 14} aria-hidden="true" />
        <span className="sync-pill-text">
          {publicationState === "staged"
            ? t("editor.syncPillDraftSaved", {
                defaultValue: "Unpublished draft saved",
              })
            : publicationState === "never-published"
              ? t("editor.syncPillDraftNeverPublished", {
                  defaultValue: "Draft saved · not published yet",
                })
              : savedJustNow
                ? t("editor.syncPillSavedJustNow", { defaultValue: "Saved just now" })
                : t("editor.syncPillSaved", { defaultValue: "Saved" })}
        </span>
      </span>
    );
  }
  return (
    <span className="sync-pill" {...statusProps}>
      {compact ? <CircleDashed {...iconProps} /> : null}
      <span className="sync-pill-text">
        {t("editor.syncPillNeverPublished", { defaultValue: "Not published yet" })}
      </span>
    </span>
  );
}

/** The open review a read shows for the draft it returned, if any. */
function openReviewOf(page: PagePayload): { versionId: string; reviewId: string } | null {
  const review = page.pending_review;
  return review && ["pending", "changes_requested"].includes(review.status)
    && page.pending_draft_version_id === page.version_id
    ? { versionId: page.version_id, reviewId: review.review_item_id }
    : null;
}

type EditorPublicationAction = "publish" | "review" | "save";

function EditorPublicationActions({
  actions = ["save", "review", "publish"],
  canRequestReview,
  onRequestReview,
  canPublish,
  canSave,
  saving,
  saveDisabledReason,
  onPublish,
  onSave,
  publishLabel,
  webPublished = false,
}: {
  actions?: readonly EditorPublicationAction[];
  canRequestReview: boolean;
  onRequestReview: () => void;
  canPublish: boolean;
  canSave: boolean;
  saving: boolean;
  saveDisabledReason?: string | null;
  onPublish: () => void;
  onSave: () => void;
  /** "Approve and publish" when publishing also approves the draft's open review. */
  publishLabel?: string;
  /** The page's web link follows each published version. */
  webPublished?: boolean;
}) {
  const { t } = useTranslation("pages");
  const webHintId = useId();
  const webHint = t("editor.publishWebHint");
  const buttons: Record<EditorPublicationAction, ReactNode> = {
    publish: (
      <button
        aria-describedby={webPublished ? webHintId : undefined}
        className={`icon-button text-button ${canPublish ? "primary" : ""}`}
        data-publication-action="publish"
        disabled={!canPublish || saving}
        key="publish"
        onClick={onPublish}
        title={webPublished ? webHint : undefined}
        type="button"
      >
        {webPublished ? <Globe aria-hidden="true" size={16} /> : null}
        {publishLabel ?? t("editor.publish", { defaultValue: "Publish" })}
      </button>
    ),
    review: (
      <button
        className="icon-button text-button"
        data-publication-action="review"
        disabled={!canRequestReview || saving}
        key="review"
        onClick={onRequestReview}
        type="button"
      >
        {t("editor.requestReview")}
      </button>
    ),
    save: (
      <button
        aria-disabled={saveDisabledReason ? true : undefined}
        className={`icon-button text-button ${canSave ? "primary" : ""}`}
        data-publication-action="save"
        disabled={(!canSave && !saveDisabledReason) || saving}
        key="save"
        onClick={onSave}
        title={saveDisabledReason ?? undefined}
        type="button"
      >
        {saving
          ? t("editor.syncSavingDraft", { defaultValue: "Saving…" })
          : t("editor.saveDraft", { defaultValue: "Save draft" })}
      </button>
    ),
  };
  return (
    <div
      aria-label={t("editor.publicationActions", {
        defaultValue: "Draft and publication actions",
      })}
      className="editor-publication-actions"
      role="group"
    >
      {actions.map((action) => buttons[action])}
      {webPublished && actions.includes("publish") ? (
        <span className="visually-hidden" id={webHintId}>
          {webHint}
        </span>
      ) : null}
    </div>
  );
}

function clearAutoSaveTimer(timerRef: { current: number | null }) {
  if (timerRef.current === null) {
    return;
  }
  window.clearTimeout(timerRef.current);
  timerRef.current = null;
}

// A dirty period keeps its first deadline. Callers may ask repeatedly as the
// revision changes, but an armed checkpoint is never replaced.
function scheduleAutosave(
  timerRef: { current: number | null },
  delayMs: number,
  callback: () => void,
) {
  if (timerRef.current !== null) {
    return;
  }
  timerRef.current = window.setTimeout(() => {
    timerRef.current = null;
    callback();
  }, delayMs);
}

function isCurrentSaveRequest(requestId: number, requestRef: { current: number }) {
  return requestRef.current === requestId;
}

function waitForPromiseOrAbort<T>(promise: Promise<T>, signal: AbortSignal) {
  if (signal.aborted) {
    return Promise.reject(new DOMException("The operation was aborted.", "AbortError"));
  }
  return new Promise<T>((resolve, reject) => {
    const abort = () => {
      signal.removeEventListener("abort", abort);
      reject(new DOMException("The operation was aborted.", "AbortError"));
    };
    signal.addEventListener("abort", abort, { once: true });
    promise.then(
      (value) => {
        signal.removeEventListener("abort", abort);
        resolve(value);
      },
      (error: unknown) => {
        signal.removeEventListener("abort", abort);
        reject(error);
      },
    );
  });
}

function throwIfAborted(signal: AbortSignal) {
  if (signal.aborted) {
    throw new DOMException("The operation was aborted.", "AbortError");
  }
}

function isEditableShortcutTarget(target: EventTarget | null) {
  if (!(target instanceof Element)) {
    return false;
  }
  return Boolean(target.closest("input, textarea, select, [contenteditable='true'], .cm-content"));
}

function hasTextSelection() {
  return Boolean(window.getSelection()?.toString());
}

function blockMenuReferenceElement(
  view: EditorViewType,
  range: { from: number; to: number } | null,
): VirtualElement | null {
  const position = range?.from ?? view.state.selection.main.from;
  const initialBox = view.coordsAtPos(position);
  if (!initialBox) {
    return null;
  }
  return {
    contextElement: view.dom,
    getBoundingClientRect() {
      const box = view.coordsAtPos(position) ?? initialBox;
      return {
        bottom: box.bottom,
        height: Math.max(0, box.bottom - box.top),
        left: box.left,
        right: box.right,
        top: box.top,
        width: Math.max(0, box.right - box.left),
        x: box.left,
        y: box.top,
      };
    },
  };
}

function clamp(value: number, min: number, max: number) {
  return Math.min(Math.max(value, min), max);
}

function clampFloatingElementPosition(
  left: number,
  top: number,
  element: HTMLElement,
): FloatingPosition {
  const viewport = visualViewportBounds();
  const width = element.offsetWidth || element.getBoundingClientRect().width;
  const height = element.offsetHeight || element.getBoundingClientRect().height;
  const minLeft = viewport.left + INLINE_TOOLBAR_MARGIN;
  const minTop = viewport.top + INLINE_TOOLBAR_MARGIN;
  const maxLeft = Math.max(
    minLeft,
    viewport.right - width - INLINE_TOOLBAR_MARGIN,
  );
  const maxTop = Math.max(
    minTop,
    viewport.bottom - height - INLINE_TOOLBAR_MARGIN,
  );
  return {
    left: clamp(left, minLeft, maxLeft),
    top: clamp(top, minTop, maxTop),
  };
}

function floatingPositionForRange(
  view: EditorViewType,
  range: { from: number; to: number },
): FloatingPosition {
  const rect = view.coordsAtPos(range.from);
  const viewport = visualViewportBounds();
  const minLeft = viewport.left + INLINE_TOOLBAR_MARGIN;
  const minTop = viewport.top + INLINE_TOOLBAR_MARGIN;
  const maxLeft = Math.max(
    minLeft,
    viewport.right - LINK_POPOVER_ESTIMATED_WIDTH - INLINE_TOOLBAR_MARGIN,
  );
  const maxTop = Math.max(
    minTop,
    viewport.bottom - COMMENT_POPOVER_ESTIMATED_HEIGHT - INLINE_TOOLBAR_MARGIN,
  );
  return {
    left: clamp(rect?.left ?? minLeft, minLeft, maxLeft),
    top: clamp(
      (rect?.bottom ?? minTop) + INLINE_TOOLBAR_MARGIN,
      minTop,
      maxTop,
    ),
  };
}

function visualViewportBounds() {
  const visualViewport = window.visualViewport;
  const left = visualViewport?.offsetLeft ?? 0;
  const top = visualViewport?.offsetTop ?? 0;
  const width = visualViewport?.width
    || window.innerWidth
    || document.documentElement.clientWidth;
  const height = visualViewport?.height
    || window.innerHeight
    || document.documentElement.clientHeight;
  return {
    bottom: top + height,
    left,
    right: left + width,
    top,
  };
}

function commandStatesForSelection(view: EditorViewType): ActiveCommandState {
  const selection = view.state.selection.main;
  const body = view.state.doc.toString();
  return Object.fromEntries(
    (EDITOR_COMMANDS as readonly EditorCommand[])
      .filter(isTextMutationCommand)
      .map((command) => [
        command.id,
        getMarkdownCommandState({
          body,
          commandId: command.mutation,
          selection: { anchor: selection.anchor, head: selection.head },
        }),
      ]),
  ) as ActiveCommandState;
}

function emptyDraft(mode: "create" | "edit", slug: string): DraftSnapshot {
  return {
    aliases: [],
    body: "",
    destinationNodeId: "",
    icon: DEFAULT_PAGE_METADATA.icon,
    pageType: DEFAULT_PAGE_METADATA.type,
    slug: mode === "create" ? "" : slug,
    tags: [],
    title: "",
  };
}

function serializeDraftBody(draft: DraftSnapshot, extraLines: string[]) {
  return serializePageDocument({
    body: draft.body,
    metadata: {
      aliases: draft.aliases,
      extraLines,
      icon: draft.icon,
      tags: draft.tags,
      type: draft.pageType,
    },
    slug: draft.slug,
    title: draft.title,
  });
}

function draftSaveFingerprint(draft: DraftSnapshot, extraLines: string[]) {
  return JSON.stringify({
    aliases: draft.aliases,
    body_md: serializeDraftBody(draft, extraLines),
    destination_node_id: draft.destinationNodeId || null,
    page_type: draft.pageType,
    tags: draft.tags,
    title: draft.title.trim(),
  });
}

function isRecentTimestamp(timestamp: string | null, now: number) {
  if (!timestamp) {
    return false;
  }
  const parsed = Date.parse(timestamp);
  return Number.isFinite(parsed) && now - parsed >= 0 && now - parsed < SAVED_JUST_NOW_MS;
}

/** A published, earlier or ended version: saving a change onto it starts a draft. */
function isFinishedVersion(page: { version_status?: string | null }) {
  return Boolean(page.version_status) && page.version_status !== "draft";
}

/**
 * Where a save that named no open draft went, in one line: the page's latest
 * shared draft, a new draft, or nowhere because nothing was left to add.
 * `savingToDraft` says the editor was saving to a draft that has since ended.
 */
function draftPlacementNotice(
  updated: PagePayload,
  savingToDraft: boolean,
  moved: boolean,
  t: TFunction<"pages">,
): string | null {
  const placement = updated.draft_placement;
  if (!placement) return null;
  const version = placement.version_no ?? null;
  const ended = savingToDraft ? placement.ended_reason ?? null : null;
  const where = placement.outcome === "unchanged"
    ? ended || moved ? t("editor.nothingMoreToSave") : null
    : placement.outcome === "joined"
      ? version != null ? t("editor.savedToLatestDraft", { version }) : t("editor.savedToLatestDraftUnnumbered")
      : version != null ? t("editor.savedToNewDraft", { version }) : t("editor.draftStarted");
  if (!where) return null;
  return ended ? `${t(`editor.draftEndedBy.${ended}`)} ${where}` : where;
}

function readPagePublicationState(page: PagePayload): {
  sessionVersionId: string | null;
  state: PublicationState;
} {
  // The payload states this outright, so the editor asks the page rather than
  // paging through version history: a page with enough newer drafts pushes its
  // published version off the end of that list and looks never-published.
  // Shared drafts remain unpublished until publication completes.
  if (page.version_status === "draft") {
    return {
      sessionVersionId: page.version_id,
      state: page.current_published_version_id ? "staged" : "never-published",
    };
  }
  if (page.version_status) {
    return { sessionVersionId: null, state: "published" };
  }
  if (page.publish_blocked_reasons?.length) {
    return { sessionVersionId: page.version_id, state: "staged" };
  }
  return { sessionVersionId: null, state: "published" };
}

async function loadSourceSuggestions(workspaceId: string) {
  try {
    const sources = await listLibraryItems(workspaceId, { limit: 100 });
    return {
      sources: Array.isArray(sources.data) ? sources.data : [],
      warning: null,
    };
  } catch {
    return {
      sources: [] as LibraryItemSummary[],
      warning: true,
    };
  }
}

export function editorMeta(
  page: PagePayload | null,
  dirty: boolean,
  t: TFunction<"pages">,
  savedJustNow: boolean,
) {
  if (!page) {
    return dirty
      ? t("editor.metaDraftNotSaved", { defaultValue: "Draft not saved yet" })
      : t("editor.metaNewDraft", { defaultValue: "New draft" });
  }
  // L-2 (260908 UI audit): the sync pill already says "Saved just now" right
  // after a save -- repeating the same fact here as a timestamp said nothing
  // new. Once the pill drops back to a plain "Saved", the exact time becomes
  // the only place that information lives, so it reappears here.
  if (!dirty && savedJustNow) {
    return "";
  }
  const time = formatDateTime(page.draft_saved_at ?? page.updated_at);
  // M-11 (260908 UI audit): this used to append `· v ${version_id.slice(0, 8)}`,
  // a raw UUID fragment with no meaning to a reader -- the timestamp alone is
  // the actionable part of "last saved".
  return t("editor.metaLastSaved", {
    defaultValue: `Last saved ${time}`,
    time,
  });
}

function formatDateTime(value: string) {
  return formatVersionTimestamp(value);
}

function getSavedRelativeTimeRefreshDelay(value: string | null, now = Date.now()) {
  if (!value) {
    return null;
  }
  const savedAt = new Date(value).getTime();
  if (!Number.isFinite(savedAt)) {
    return null;
  }
  const elapsedSeconds = Math.max(0, Math.floor((now - savedAt) / 1000));
  if (elapsedSeconds < 60) {
    return 1000;
  }
  if (elapsedSeconds < 60 * 60) {
    return (60 - (elapsedSeconds % 60)) * 1000;
  }
  if (elapsedSeconds < 24 * 60 * 60) {
    return (60 * 60 - (elapsedSeconds % (60 * 60))) * 1000;
  }
  if (elapsedSeconds < 7 * 24 * 60 * 60) {
    return (24 * 60 * 60 - (elapsedSeconds % (24 * 60 * 60))) * 1000;
  }
  return null;
}

function escapeLinkText(value: string) {
  return value.replace(/\\/g, "\\\\").replace(/\]/g, "\\]");
}

// Mirror editorPaste's safeMarkdownDestination for the link dialog: reject
// control characters and non-http(s)/mailto schemes (relative paths pass), and
// percent-encode the characters that end a CommonMark destination early.
const LINK_ALLOWED_SCHEMES = new Set(["http", "https", "mailto"]);

function normalizeLinkDestination(value: string) {
  const trimmed = value.trim().replace(/[\r\n]/g, "");
  if (!trimmed || /[\u0000-\u001F\u007F]/.test(trimmed)) {
    return "";
  }
  const scheme = /^([A-Za-z][A-Za-z0-9+.-]*):/.exec(trimmed)?.[1].toLowerCase();
  if (scheme && !LINK_ALLOWED_SCHEMES.has(scheme)) {
    return "";
  }
  return trimmed
    .replace(/ /g, "%20")
    .replace(/\(/g, "%28")
    .replace(/\)/g, "%29")
    .replace(/</g, "%3C")
    .replace(/>/g, "%3E");
}

function readEditorPreference(key: string): { mode: EditorMode; splitPercent: number } {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) {
      return { mode: "source", splitPercent: 50 };
    }
    const parsed = JSON.parse(raw) as Partial<{
      mode: EditorMode;
      split: boolean;
      splitPercent: number;
    }>;
    if (parsed.mode === "split" || (parsed.mode === "source" && parsed.split)) {
      return { mode: "split", splitPercent: clampSplitPercent(parsed.splitPercent ?? 50) };
    }
    return {
      mode: parsed.mode === "reading" ? "reading" : "source",
      splitPercent: clampSplitPercent(parsed.splitPercent ?? 50),
    };
  } catch {
    return { mode: "source", splitPercent: 50 };
  }
}

function writeEditorPreference(
  key: string,
  preference: { mode: EditorMode; splitPercent: number },
) {
  try {
    window.localStorage.setItem(key, JSON.stringify(preference));
  } catch {
    // Ignore storage failures; editor mode remains available for the current session.
  }
}

function clampSplitPercent(value: number) {
  return Math.min(60, Math.max(40, Number.isFinite(value) ? value : 50));
}

function nextEditorMode(
  current: EditorMode,
  singlePaneViewport = false,
): EditorMode {
  const modes = singlePaneViewport ? EDITOR_MODES.slice(0, 2) : EDITOR_MODES;
  const currentIndex = Math.max(0, modes.indexOf(current));
  return modes[(currentIndex + 1) % modes.length];
}

function isSinglePaneEditorViewport() {
  if (typeof window === "undefined") {
    return false;
  }
  return (
    (window.innerWidth || document.documentElement.clientWidth) <=
    SINGLE_PANE_EDITOR_MAX_WIDTH
  );
}

function isStackedSplitEditorViewport() {
  if (typeof window === "undefined") {
    return false;
  }
  const width = window.innerWidth || document.documentElement.clientWidth;
  return width > SINGLE_PANE_EDITOR_MAX_WIDTH && width <= 1023;
}

function isCompactActionBarViewport() {
  if (typeof window === "undefined") {
    return false;
  }
  return (
    (window.innerWidth || document.documentElement.clientWidth) <=
    COMPACT_ACTION_BAR_MAX_WIDTH
  );
}

function isContextRailDrawerViewport() {
  if (typeof window === "undefined") {
    return false;
  }
  return (
    (window.innerWidth || document.documentElement.clientWidth) <=
    CONTEXT_RAIL_DRAWER_MAX_WIDTH
  );
}

function isCompactEditorViewport() {
  if (typeof window === "undefined") {
    return false;
  }
  const width = window.innerWidth || document.documentElement.clientWidth;
  const height = window.innerHeight || document.documentElement.clientHeight;
  if (width <= COMPACT_EDITOR_MAX_WIDTH || height <= COMPACT_EDITOR_MAX_HEIGHT) {
    return true;
  }
  return (
    width <= COMPACT_EDITOR_TOUCH_MAX_WIDTH &&
    window.matchMedia?.(COARSE_POINTER_QUERY).matches === true
  );
}

function isCompactTitleInBarViewport() {
  if (typeof window === "undefined") {
    return false;
  }
  const width = window.innerWidth || document.documentElement.clientWidth;
  const height = window.innerHeight || document.documentElement.clientHeight;
  return (
    width >= COMPACT_TITLE_IN_BAR_MIN_WIDTH ||
    (width >= COMPACT_TITLE_IN_BAR_SHORT_MIN_WIDTH && height <= COMPACT_EDITOR_MAX_HEIGHT)
  );
}

function normalizeInitialTitle(value: string | null) {
  return value?.trim() ?? "";
}

// Preserve explicit text so the shared policy can report invalid characters
// or length without rewriting an author's input.
function normalizeTitleInput(value: string) {
  return value;
}

// Walk parent_id links from the destination node up to the root so the editor
// expands only that path (and collapses everything else).
function ancestorPathNodeIds(
  nodes: TreeNodePayload[],
  parentNodeId: string | null,
): string[] {
  if (!parentNodeId) {
    return [];
  }
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const path: string[] = [];
  const seen = new Set<string>();
  let current = byId.get(parentNodeId);
  while (current && !seen.has(current.id)) {
    seen.add(current.id);
    path.push(current.id);
    current = current.parent_id ? byId.get(current.parent_id) : undefined;
  }
  return path;
}

function chooseCreateDestination(
  nodes: TreeNodePayload[],
  requestedNodeId: string | null,
) {
  if (
    requestedNodeId &&
    nodes.some((node) => node.id === requestedNodeId && node.can_have_children)
  ) {
    return requestedNodeId;
  }
  // A page a person deliberately authored belongs at the Context root. Inbox is
  // the staging area for writes that arrive WITHOUT a directory — MCP tool
  // writes and Ask captures, which route through the backend services and never
  // reach this editor. Sending hand-authored pages there too made the New item
  // dialog's "Context" row mean Inbox for pages and the section root for
  // folders. Edit-mode fallbacks below still use chooseDefaultDestination.
  return (
    nodes.find((node) => node.slug === "context" && node.can_have_children)?.id ??
    chooseDefaultDestination(nodes)
  );
}

function chooseDefaultDestination(nodes: TreeNodePayload[]) {
  return (
    nodes.find((node) => node.slug === "inbox" && node.can_have_children)?.id ??
    nodes.find((node) => node.slug === "context" && node.can_have_children)?.id ??
    nodes.find((node) => node.can_have_children)?.id ??
    ""
  );
}

function isTreeDescendant(
  candidate: TreeNodePayload,
  ancestorNodeId: string,
  nodes: TreeNodePayload[],
) {
  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const seen = new Set<string>();
  let parentId = candidate.parent_id;
  while (parentId && !seen.has(parentId)) {
    if (parentId === ancestorNodeId) {
      return true;
    }
    seen.add(parentId);
    parentId = nodeById.get(parentId)?.parent_id ?? null;
  }
  return false;
}
