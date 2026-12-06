import {
  BookOpen,
  Download,
  FileArchive,
  FileText,
  Pencil,
  RefreshCw,
  Trash2,
  Upload,
} from "lucide-react";
import type { TFunction } from "i18next";
import {
  type ChangeEvent,
  type DragEvent,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { NotFoundScreen } from "../errors/NotFoundScreen";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";

import { ApiError } from "../../shared/api/client";
import { translate } from "../../shared/i18n";
import {
  addLibraryItemVersion,
  deleteLibraryItem,
  fetchLibraryOriginal,
  getLibraryCapabilities,
  isProtectedLibraryOriginalUrl,
  libraryOriginalRequiresWarning,
  UNAVAILABLE_LIBRARY_CAPABILITIES,
  libraryUploadAccept,
  listLibraryItemReferences,
  listLibraryItems,
  readLibraryArtifact,
  readLibraryVersion,
  LibraryUploadApiError,
  matchingLibraryFormat,
  readLibraryItem,
  retryLibraryConversion,
  uploadLibraryFile,
} from "../../shared/api/library";
import type {
  LibraryCapabilities,
  LibraryArtifactPayload,
  LibraryItemDetail,
  LibraryItemReference,
  LibraryItemSummary,
  LibraryItemVersionPayload,
} from "../../shared/api/library";
import {
  createTreeFolder,
  deleteTreeNode,
  fetchTreeNodeIndexPreview,
} from "../../shared/api/workspace";
import type { TreeNodePayload } from "../../shared/api/workspace";
import { Breadcrumbs } from "../../shared/components/Breadcrumbs";
import { ConfirmDialog } from "../../shared/components/ConfirmDialog";
import { WorkspaceFirstUseChecklist } from "../../shared/components/FirstUseChecklist";
import {
  NewItemDialog,
  type NewItemType,
} from "../../shared/components/NewItemDialog";
import {
  DeleteTreeNodeDialog,
  MoveTreeNodeDialog,
  RenameTreeNodeDialog,
} from "../../shared/components/TreeNodeActionDialogs";
import { HistoryCard } from "../../shared/components/HistoryCard";
import { HistoryGraphList } from "../../shared/components/HistoryGraphList";
import { ListPanelHeader } from "../../shared/components/ListPanelHeader";
import { ReaderTabs } from "../../shared/components/ReaderTabs";
import { RecentItemsList } from "../../shared/components/RecentItemsList";
import { RouteLoading } from "../../shared/components/RouteLoading";
import { StatusBanner } from "../../shared/components/StatusBanner";
import { StatusPill } from "../../shared/components/StatusPill";
import { TreeRail } from "../../shared/components/TreeRail";
import { TreeIndexPreview } from "../../shared/components/TreeIndexPreview";
import { isSemanticSectionRoot } from "../../shared/components/treeSectionRoot";
import { WorkspaceLayout } from "../../shared/components/WorkspaceLayout";
import { targetBreadcrumbs } from "../../shared/components/treeBreadcrumbs";
import {
  deletedSubtree,
  treeNodeActions,
} from "../../shared/components/treeNodeActions";
import { useFolderRouteCheck } from "../../shared/components/useFolderRouteCheck";
import { useTreeScreenData } from "../../shared/components/useTreeScreenData";
import {
  resolveExpandedNodeIds,
  TREE_EXPANDED_PARAM,
  nextExpandedNodeIds,
  writeExpandedNodeIdsToStorage,
} from "../../shared/components/treeRouteState";
import { useAsyncLoad } from "../../shared/hooks/useAsyncLoad";
import { useScreenEntryRefresh } from "../../shared/hooks/useScreenEntryRefresh";
import { useStillOnRoute } from "../../shared/hooks/useStillOnRoute";
import { useDocumentTitle } from "../../shared/hooks/useDocumentTitle";
import { formatVersionTimestamp } from "../../shared/lib/datetime";
import { domainLabel } from "../../shared/lib/domainLabel";
import { buildHistoryGraph } from "../../shared/lib/historyGraph";
import { isAbortError } from "../../shared/lib/abortError";
import { createUuidV4 } from "../../shared/lib/uuidV4";
import {
  contextPageHref,
  useRouteWorkspaceId,
  useWorkspaceRoute,
  withWorkspaceQuery,
  workspacePath,
  workspaceTargetHref,
} from "../../shared/lib/workspaceRoutes";
import { libraryHistoryNodes } from "./libraryHistory";
import {
  UploadQueue,
  type ResilientUploadQueueStatus,
} from "../../shared/media/uploadQueue";
import { isEditorRole } from "../../shared/workspace/permissions";
import { useOptionalAuth } from "../../shared/auth/AuthContext";
import { useOptionalWorkspaceContext } from "../../shared/workspace/WorkspaceContext";
import { ArtifactChatsSection } from "../mcp-chats/ArtifactChatsSection";
import { LibrarySemanticMarkdownEditor } from "./LibrarySemanticMarkdownEditor";
import {
  currentVersionStatusKey,
  previewVersionId,
  PreviewPane,
} from "./preview/PreviewPane";

type LibraryState = {
  workspaceId: string;
  capabilities: LibraryCapabilities;
  selectedArtifactId: string | null;
  selectedArtifact: LibraryArtifactPayload | null;
  selectedArtifactVersion: LibraryItemVersionPayload | null;
};

type UploadStatus = ResilientUploadQueueStatus;

type UploadEntry = {
  id: string;
  file: File;
  operationId: string;
  parentNodeId: string | null;
  status: UploadStatus;
  message?: string;
  retryable?: boolean;
  retryAfterSeconds?: number | null;
  retryAvailableAt?: number | null;
};

const LIBRARY_NEW_ITEM_TYPE_ORDER: readonly NewItemType[] = [
  "upload",
  "folder",
];

class LibraryRouteTargetNotFoundError extends Error {}

export function LibraryScreen() {
  const { t } = useTranslation("library");
  const routeWorkspaceId = useRouteWorkspaceId();
  const route = useWorkspaceRoute();
  const location = useLocation();
  const navigate = useNavigate();
  // Codex #25: hide write affordances from viewers (the backend re-enforces).
  const auth = useOptionalAuth();
  const workspaceContext = useOptionalWorkspaceContext();
  const routeWorkspace = (workspaceContext?.workspaces ?? []).find(
    (workspace) => workspace.id === routeWorkspaceId,
  ) ?? (workspaceContext?.selectedWorkspace?.id === routeWorkspaceId
    ? workspaceContext.selectedWorkspace
    : null);
  const canEdit = isEditorRole(routeWorkspace?.role);
  const [expandedNodeIds, setExpandedNodeIds] = useState<string[]>([]);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadEntries, setUploadEntries] = useState<UploadEntry[]>([]);
  const [renameNode, setRenameNode] = useState<TreeNodePayload | null>(null);
  const [moveNode, setMoveNode] = useState<TreeNodePayload | null>(null);
  const [deleteNode, setDeleteNode] = useState<TreeNodePayload | null>(null);
  const [deleteItem, setDeleteItem] = useState<LibraryItemDetail | null>(null);
  const [errorActionLink, setErrorActionLink] = useState<string | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);
  // Fixed load-more page size — the page-size selector was removed workspace-wide.
  const pageSize = 10;
  const fileInputRef = useRef<HTMLInputElement>(null);
  const uploadQueueRef = useRef<UploadQueue<UploadEntry, true> | null>(null);
  const uploadRunGenerationRef = useRef(0);
  const uploadWorkspaceIdRef = useRef<string | null>(routeWorkspaceId);
  const uploadParentNodeIdRef = useRef<string | null>(null);
  const uploadSequenceRef = useRef(0);
  // A route target expands its ancestors once. Subsequent tree/detail refreshes
  // must preserve an intentional user collapse instead of reopening the path.
  const revealedRouteTargetRef = useRef<string | null>(null);
  const expandedWorkspaceRef = useRef<string | null>(null);
  const appliedLoadRef = useRef<string | null>(null);
  useLayoutEffect(() => {
    uploadWorkspaceIdRef.current = routeWorkspaceId;
    return () => {
      uploadWorkspaceIdRef.current = null;
      uploadRunGenerationRef.current += 1;
    };
  }, [routeWorkspaceId]);
  useEffect(() => {
    uploadRunGenerationRef.current += 1;
    uploadQueueRef.current = null;
    setIsUploading(false);
    setUploadEntries([]);
    setErrorActionLink(null);
  }, [routeWorkspaceId]);
  const [routeNotFoundKey, setRouteNotFoundKey] = useState<string | null>(null);
  const [itemUnavailableNotice, setItemUnavailableNotice] = useState<string | null>(null);
  const [uploadNotice, setUploadNotice] = useState<string | null>(null);
  const [uploadNoticeActionLink, setUploadNoticeActionLink] = useState<string | null>(null);
  const routeIdentity = `${routeWorkspaceId}:${location.pathname}`;
  const stillOnRoute = useStillOnRoute(routeIdentity);
  useEffect(() => {
    setRouteNotFoundKey(null);
  }, [routeWorkspaceId, route?.suffix, route?.targetId]);
  useEffect(() => {
    setUploadNotice(null);
    setUploadNoticeActionLink(null);
  }, [routeWorkspaceId]);
  useEffect(() => {
    setItemUnavailableNotice(null);
  }, [routeWorkspaceId]);
  const [searchParams] = useSearchParams();
  const requestedTargetId = route?.targetId ?? null;
  // The open item's detail: read by the item effect alone, apart from the
  // screen's load, so a reload never replaces an open reader. It belongs to
  // the route visit that read it; another visit reads its own.
  const [itemDetail, setItemDetail] = useState<{
    workspaceId: string;
    route: string;
    detail: LibraryItemDetail;
  } | null>(null);
  // Changes the open detail, if it is that item's in that workspace.
  const updateItemDetail = useCallback(
    (workspaceId: string, itemId: string, update: (detail: LibraryItemDetail) => LibraryItemDetail | null) => {
      setItemDetail((current) => {
        if (current?.workspaceId !== workspaceId || current.detail.id !== itemId) return current;
        const detail = update(current.detail);
        return detail ? { ...current, detail } : null;
      });
    },
    [],
  );
  const {
    data: state,
    revision: loadRevision,
    error,
    reload,
    setError,
  } = useAsyncLoad<LibraryState>(
    async (): Promise<LibraryState> => {
      const workspaceId = routeWorkspaceId;
      const capabilities = getLibraryCapabilities(workspaceId).catch(
        () => UNAVAILABLE_LIBRARY_CAPABILITIES,
      );
      // The route's item detail is read by the item effect below.
      let selectedArtifact: LibraryArtifactPayload | null = null;
      let selectedArtifactVersion: LibraryItemVersionPayload | null = null;
      if (route?.targetKind === "artifact" && route.targetId) {
        try {
          selectedArtifact = await readLibraryArtifact(workspaceId, route.targetId);
          selectedArtifactVersion = await readLibraryVersion(
            workspaceId,
            selectedArtifact.library_item_version_id,
          );
        } catch (exc) {
          if (exc instanceof ApiError && exc.status === 404) {
            throw new LibraryRouteTargetNotFoundError();
          }
          throw exc;
        }
      }
      return {
        workspaceId,
        capabilities: await capabilities,
        selectedArtifactId: selectedArtifact?.id ?? null,
        selectedArtifact,
        selectedArtifactVersion,
      };
    },
    [routeWorkspaceId, route?.targetKind === "artifact" ? route.targetId : null, t],
    {
      errorMessage: t("errors.load"),
      formatError: (exc, fallback) => {
        if (exc instanceof LibraryRouteTargetNotFoundError) {
          setRouteNotFoundKey(`${routeWorkspaceId}:${route?.suffix ?? "library"}`);
          return "Library target not found";
        }
        return libraryErrorMessage(exc, fallback);
      },
      fallbackData: {
        workspaceId: routeWorkspaceId,
        capabilities: UNAVAILABLE_LIBRARY_CAPABILITIES,
        selectedArtifactId: null,
        selectedArtifact: null,
        selectedArtifactVersion: null,
      },
    },
  );

  // The tree and the list: every read of them, and what the screen removes
  // or adds before the server answers, goes through this one owner.
  const collection = useTreeScreenData<LibraryItemSummary>({
    section: "library",
    workspaceId: routeWorkspaceId,
    listKey: String(pageSize),
    listTargetKind: "library_item",
    routeTargetId: requestedTargetId,
    // The routed artifact and the capabilities: the screen's load, which
    // orders and shows its own answers and makes its own first read.
    readRouteData: async (_workspaceId, { first }) => {
      if (!first) await reload();
    },
    fetchPage: async (workspaceId, cursor) => {
      const page = await listLibraryItems(workspaceId, {
        limit: pageSize,
        cursor: cursor ?? undefined,
      });
      return { items: page.data, nextCursor: page.next_cursor, total: page.total };
    },
    updateExpandedNodeIds: setStoredExpandedNodeIds,
    onError: (exc, read) =>
      setError(
        libraryErrorMessage(exc, read === "refresh" ? t("errors.refreshTree") : t("errors.load")),
      ),
  });
  const libraryTree = libraryExplorerTreeNodes(collection.tree ?? []);
  useFolderRouteCheck({
    workspaceId: routeWorkspaceId,
    section: "library",
    folderId: route?.targetKind === "folder" ? route.targetId : null,
    tree: collection.tree,
    refreshToken: collection.openTargetToken,
    onNotFound: () => setRouteNotFoundKey(`${routeWorkspaceId}:${route?.suffix ?? "library"}`),
    onError: (exc) => setError(libraryErrorMessage(exc, t("errors.load"))),
  });

  // Entering the home refreshes what its own query did not just load: the
  // screen's route data and, separately, the tree and the list.
  const homeEntry = { isHome: requestedTargetId === null && !route?.create };
  useScreenEntryRefresh(workspacePath(routeWorkspaceId, "library"), reload, {
    ...homeEntry,
    queryDeps: [routeWorkspaceId, route?.targetKind === "artifact" ? route.targetId : null, t],
  });
  useScreenEntryRefresh(
    workspacePath(routeWorkspaceId, "library"),
    () => void collection.read({ tree: true, list: true }),
    { ...homeEntry, queryDeps: [routeWorkspaceId, pageSize] },
  );

  // A load opens the path to its target once, when the tree is there: on a
  // workspace's first tree from the stored or linked expansion, then for a
  // newly loaded target. Later reads keep an intentional collapse. Before
  // paint, so the tree never shows that path closed first.
  const treeReady = collection.tree !== null;
  useLayoutEffect(() => {
    if (!treeReady || !state || state.workspaceId !== routeWorkspaceId) return;
    const expansionTargetId = route?.targetKind === "artifact"
      ? state.selectedArtifactVersion?.library_item_id ?? null
      : requestedTargetId;
    const selectedNode = expansionTargetId
      ? (libraryTree.find(
          (node) =>
            node.id === expansionTargetId ||
            node.target_id === expansionTargetId,
        ) ?? null)
      : null;
    const selectedNodeId = selectedNode?.id ?? null;
    const loadKey = `${state.workspaceId}:${loadRevision}`;
    if (appliedLoadRef.current === loadKey) return;
    appliedLoadRef.current = loadKey;
    const revealKey = selectedNodeId ? `${state.workspaceId}:${selectedNodeId}` : null;
    const workspaceChanged = expandedWorkspaceRef.current !== state.workspaceId;
    if (workspaceChanged) {
      setExpandedNodeIds(
        resolveExpandedNodeIds(
          libraryTree,
          searchParams.get(TREE_EXPANDED_PARAM),
          selectedNodeId,
          { defaultMode: "none", storageKey: "library", workspaceId: routeWorkspaceId },
        ),
      );
    } else if (revealKey && revealedRouteTargetRef.current !== revealKey) {
      setExpandedNodeIds((current) =>
        resolveExpandedNodeIds(libraryTree, current.join(","), selectedNodeId, {
          defaultMode: "none",
        }),
      );
    }
    expandedWorkspaceRef.current = state.workspaceId;
    revealedRouteTargetRef.current = revealKey;
    // Runs once per load (loadKey); the tree and route are read as they are then.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [treeReady, state, loadRevision, routeWorkspaceId]);

  const routedItemId = route?.targetKind === "item"
    ? route.targetId
    : route?.targetKind === "artifact"
      ? state?.selectedArtifactId === route.targetId
        ? state.selectedArtifactVersion?.library_item_id ?? null
        : null
      : null;
  const itemRouteKey = `${routeWorkspaceId}:${route?.suffix ?? "library"}`;
  const selectedDetail =
    routedItemId &&
    itemDetail?.route === itemRouteKey &&
    itemDetail.detail.id === routedItemId
      ? itemDetail.detail
      : null;
  // The route's item, of an item route or of the artifact loaded, is read
  // here and only here: on every route that names it and again on the
  // screen's open-target token (Refresh, selection). It is shown once this
  // route has read it, unless the detail changed on screen meanwhile (an
  // upload, polling). Unless the route is already found missing. An item
  // the screen lists that is gone was deleted elsewhere: it leaves the
  // screen with a notice. One the screen does not know is Not Found.
  const routeNotFound = routeNotFoundKey === itemRouteKey;
  const { lists: collectionLists, openTargetToken } = collection;
  // The open-target token the detail on screen was read at.
  const readTokenRef = useRef(0);
  // Leaving the route leaves its detail: a later visit reads its own.
  useEffect(
    () => () => setItemDetail((current) => (current?.route === itemRouteKey ? null : current)),
    [itemRouteKey],
  );
  useEffect(() => {
    if (!routeWorkspaceId || routeNotFound || !routedItemId) {
      return;
    }
    if (selectedDetail && readTokenRef.current === openTargetToken) {
      return;
    }
    const workspaceId = routeWorkspaceId;
    const itemId = routedItemId;
    const routeKey = itemRouteKey;
    const token = openTargetToken;
    const startedDetail = selectedDetail;
    let cancelled = false;
    void readLibraryItem(workspaceId, itemId)
      .then((detail) => {
        if (cancelled) return;
        if (detail.id !== itemId) {
          setRouteNotFoundKey(routeKey);
          return;
        }
        // Shown only if the detail did not change meanwhile (an upload,
        // polling); the change runs this effect again.
        setItemDetail((current) => {
          const shown = current?.route === routeKey && current.detail.id === itemId ? current.detail : null;
          if (shown !== startedDetail) return current;
          readTokenRef.current = token;
          return { workspaceId, route: routeKey, detail };
        });
      })
      .catch((exc) => {
        if (cancelled) return;
        if (exc instanceof ApiError && exc.status === 404) {
          if (!collectionLists(itemId)) {
            setRouteNotFoundKey(routeKey);
            return;
          }
          removeUnavailableItem(itemId);
          setItemUnavailableNotice(
            t("errors.itemUnavailable", {
              defaultValue: "That Library item is no longer available. It was removed from the list.",
            }),
          );
          return;
        }
        setError(libraryErrorMessage(exc, t("errors.loadDetail")));
      });
    return () => {
      cancelled = true;
    };
    // One read per route visit: removeUnavailableItem reads the screen as it
    // is when the item answers, and a language change is no reason to read
    // (or blank) the open item again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [collectionLists, itemRouteKey, openTargetToken, routedItemId, routeNotFound, routeWorkspaceId, selectedDetail, setError]);
  const readerDetail = selectedDetail && route?.targetKind === "artifact" && state?.selectedArtifactVersion
    ? libraryDetailAtArtifactVersion(
        selectedDetail,
        state.selectedArtifactVersion,
        state.selectedArtifact,
      )
    : selectedDetail;
  // A detail read updates its listed row, in the first page and the
  // Load-more rows alike, once it arrives and a list is shown: reopening an
  // item shows the detail already read without patching its row again.
  const { patchItems } = collection;
  const listShown = collection.items !== null;
  const patchedDetailRef = useRef<LibraryItemDetail | null>(null);
  useEffect(() => {
    if (selectedDetail && listShown && patchedDetailRef.current !== selectedDetail) {
      patchedDetailRef.current = selectedDetail;
      patchItems((items) => updateLibraryItemSummaries(items, selectedDetail));
    }
  }, [listShown, patchItems, selectedDetail]);

  const overviewItems = collection.items ?? [];
  const overviewHasMore = collection.hasMore;
  const overviewTotal = collection.total;

  function selectLibraryItem(libraryItemId: string) {
    if (!state) {
      return;
    }
    setErrorActionLink(null);
    setError(null);
    setItemUnavailableNotice(null);
    // Choosing an item reads it again, the open one too.
    collection.reloadOpenTarget();
    navigate(workspaceTargetHref(routeWorkspaceId, "library", libraryItemId, "item"), { replace: true });
  }

  const selectedProcessingStatus = selectedDetail
    ? libraryProcessingStatus(selectedDetail)
    : null;
  const shouldPollSelectedItem = isPollingStatus(selectedProcessingStatus);
  // The detail on screen when a poll starts: like every detail read, a poll
  // is shown only if the detail did not change meanwhile (an upload, Refresh).
  const shownDetailRef = useRef<LibraryItemDetail | null>(null);
  useLayoutEffect(() => {
    shownDetailRef.current = selectedDetail;
  });
  useEffect(() => {
    const workspaceId = state?.workspaceId;
    const itemId = selectedDetail?.id;
    if (!workspaceId || !itemId || !shouldPollSelectedItem) {
      return;
    }
    if (route?.targetKind === "artifact") return;
    let cancelled = false;
    let timeoutId: ReturnType<typeof setTimeout> | null = null;
    let delayMs = 1_000;

    const schedule = (delay: number) => {
      if (cancelled || document.visibilityState === "hidden") return;
      if (timeoutId) clearTimeout(timeoutId);
      timeoutId = setTimeout(() => void poll(), delay);
    };
    const poll = async () => {
      if (cancelled || document.visibilityState === "hidden") return;
      const startedDetail = shownDetailRef.current;
      try {
        const detail = await readLibraryItem(workspaceId, itemId);
        if (cancelled) return;
        updateItemDetail(workspaceId, itemId, (current) =>
          current === startedDetail ? detail : current,
        );
      } catch {
        // The next poll reads again.
      }
      // Polling ends when the detail shown is done processing (this
      // effect's cleanup), not on an answer the screen may not show.
      delayMs = Math.min(delayMs * 2, 10_000);
      schedule(delayMs);
    };
    const handleVisibilityChange = () => {
      if (document.visibilityState === "hidden") {
        if (timeoutId) clearTimeout(timeoutId);
        timeoutId = null;
      } else {
        schedule(0);
      }
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);
    schedule(delayMs);
    return () => {
      cancelled = true;
      if (timeoutId) clearTimeout(timeoutId);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, [
    updateItemDetail,
    shouldPollSelectedItem,
    route?.targetKind,
    selectedDetail?.current_version?.id,
    selectedDetail?.id,
    state?.workspaceId,
  ]);

  async function createFolder(input: {
    parentNodeId: string | null;
    slug?: string;
    title: string;
  }) {
    if (!state) {
      return;
    }
    const originRouteIdentity = routeIdentity;
    if (input.parentNodeId && !libraryTree.some(
      (node) => node.id === input.parentNodeId && node.section === "library" && node.can_have_children,
    )) {
      setError(t("errors.folderParentUnavailable", { defaultValue: "The selected folder is unavailable" }));
      return;
    }
    clearError();
    const folder = await createTreeFolder(state.workspaceId, {
      parent_id: input.parentNodeId,
      section: "library",
      slug: input.slug,
      title: input.title,
    });
    // Shown at once, and kept until a tree read taken after it is shown.
    collection.addLocally(folder);
    await collection.read({ reveal: [folder.parent_id] });
    if (!stillOnRoute(originRouteIdentity)) return;
    navigate(withWorkspaceQuery(
      workspaceTargetHref(routeWorkspaceId, "library", folder.id, "folder"),
      searchParams,
    ), { replace: true });
  }

  const treeEdits = treeNodeActions({
    workspaceId: state?.workspaceId,
    dropReason: "Drag-and-drop move in Library explorer",
    failureMessages: {
      move: t("errors.moveTreeNode"),
      reorder: t("errors.reorderTreeNode"),
    },
    clearError,
    showError: (exc, fallback) => setError(libraryErrorMessage(exc, fallback)),
    refresh: async (change) => {
      await collection.read(change);
    },
  });

  async function deleteTreeNodeById(node: TreeNodePayload) {
    if (!state) {
      return;
    }
    clearError();
    const deleted = deletedSubtree(collection.tree ?? [], node.id, "library_item");
    // The open folder or item, read from the route; an artifact route opens
    // its item once that artifact is the one loaded.
    const openTargetId =
      route?.targetKind === "artifact"
        ? state.selectedArtifactId === route.targetId
          ? state.selectedArtifactVersion?.library_item_id
          : null
        : route?.targetId;
    const opensDeleted =
      !!openTargetId &&
      (deleted.nodeIds.has(openTargetId) || deleted.targetIds.has(openTargetId));
    const originRouteIdentity = routeIdentity;
    await deleteTreeNode(state.workspaceId, node.id);
    // The deleted nodes and their archived items leave the screen now and
    // stay gone, whatever answer already on its way lands later. Deleting
    // the open item or folder returns to the Library home with them, so the
    // route never looks for what it deleted.
    collection.removeLocally(deleted);
    if (opensDeleted && stillOnRoute(originRouteIdentity)) {
      navigate(withWorkspaceQuery(workspacePath(routeWorkspaceId, "library"), searchParams), { replace: true });
    }
    await collection.read({ tree: true, list: true });
  }

  // An item deleted from its dialog, or found unavailable when opened,
  // leaves the screen at once and stays out of every answer on its way.
  function removeUnavailableItem(itemId: string) {
    collection.removeLocally({ targetIds: [itemId] });
    updateItemDetail(routeWorkspaceId, itemId, () => null);
    navigate(withWorkspaceQuery(workspacePath(routeWorkspaceId, "library"), searchParams), { replace: true });
  }

  function copyTreeNodeLink(node: TreeNodePayload) {
    const path = node.target_kind === "library_item" && node.target_id
      ? workspaceTargetHref(routeWorkspaceId, "library", node.target_id, "item")
      : workspaceTargetHref(routeWorkspaceId, "library", node.id, "folder");
    const href =
      typeof window === "undefined" ? path : `${window.location.origin}${path}`;
    void navigator.clipboard?.writeText(href);
  }

  async function handleFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.currentTarget.files ?? []);
    event.currentTarget.value = "";
    const parentNodeId = uploadParentNodeIdRef.current;
    uploadParentNodeIdRef.current = null;
    await uploadFiles(files, parentNodeId);
  }

  async function uploadFiles(files: File[], parentNodeId?: string | null) {
    if (!state || files.length === 0) {
      return;
    }
    let entries: UploadEntry[];
    try {
      entries = files.map((file) => ({
        id: `${Date.now()}-${uploadSequenceRef.current++}`,
        file,
        operationId: createUuidV4(),
        parentNodeId: parentNodeId ?? null,
        status: "queued" as const,
      }));
    } catch {
      setErrorActionLink(null);
      setError(t("errors.upload"));
      return;
    }
    setUploadEntries(entries);
    await runUploadEntries(entries);
  }

  async function retryUpload(id: string, retryClock: number) {
    if (!state || isUploading) {
      return;
    }
    const entry = uploadEntries.find((candidate) => candidate.id === id);
    if (
      !entry ||
      !["failed", "cancelled", "outcome-unknown"].includes(entry.status) ||
      (entry.status === "failed" && entry.retryable !== true)
    ) {
      return;
    }
    if (
      entry.retryAvailableAt !== null &&
      entry.retryAvailableAt !== undefined &&
      retryClock < entry.retryAvailableAt
    ) {
      return;
    }
    const retryEntry: UploadEntry = {
      ...entry,
      status: "queued",
      message: undefined,
      retryable: undefined,
      retryAfterSeconds: null,
      retryAvailableAt: null,
    };
    setUploadEntries((current) =>
      current.map((candidate) => (candidate.id === id ? retryEntry : candidate)),
    );
    await runUploadEntries([retryEntry]);
  }

  async function runUploadEntries(entries: UploadEntry[]) {
    if (!state || entries.length === 0) {
      return;
    }
    const originWorkspaceId = state.workspaceId;
    const originRouteIdentity = routeIdentity;
    const runGeneration = ++uploadRunGenerationRef.current;
    const isCurrentRun = () =>
      uploadRunGenerationRef.current === runGeneration &&
      uploadWorkspaceIdRef.current === originWorkspaceId &&
      routeWorkspaceId === originWorkspaceId;
    const isOriginRoute = () => stillOnRoute(originRouteIdentity);
    setIsUploading(true);
    clearError();
    const failures: { file: File; error: unknown }[] = [];
    const uploadedById = new Map<string, LibraryItemDetail>();
    const errorsById = new Map<string, unknown>();
    try {
      const batchLimit = state.capabilities.max_files_per_batch;
      const queue = new UploadQueue<UploadEntry, true>({
        async upload(entry, signal) {
          const index = entries.findIndex((candidate) => candidate.id === entry.id);
          const validationError = validateLibraryUploadFile(entry.file, state.capabilities, t);
          if (validationError) {
            const error = new LibraryUploadValidationError(validationError);
            errorsById.set(entry.id, error);
            throw error;
          }
          if (index >= batchLimit) {
            const error = new LibraryUploadValidationError(t("upload.errors.batchLimit", {
              count: batchLimit,
              defaultValue: "Select no more than {{count}} files at once.",
            }));
            errorsById.set(entry.id, error);
            throw error;
          }
          try {
            uploadedById.set(entry.id, await uploadLibraryFile(
              state.workspaceId,
              entry.file,
              {
                operationId: entry.operationId,
                parentNodeId: entry.parentNodeId,
                signal,
              },
            ));
          } catch (error) {
            errorsById.set(entry.id, error);
            throw error;
          }
        },
        errorMessage: (error) =>
          libraryUploadError(error, t("errors.upload"), routeWorkspaceId).message,
        onChange: (entry) => {
          if (!isCurrentRun()) return;
          const failure = entry.status === "failed"
            ? libraryUploadRetryMetadata(errorsById.get(entry.id))
            : null;
          updateUploadEntry(
            entry.id,
            entry.status,
            entry.message,
            failure?.retryable,
            failure?.retryAfterSeconds,
            failure?.retryAvailableAt,
          );
        },
      }, { activeCancelOutcomeUnknown: true });
      uploadQueueRef.current = queue;
      await Promise.all(entries.map((entry) => queue.enqueue(entry.id, entry)));
      for (const entry of queue.snapshot()) {
        if (entry.status === "failed") {
          failures.push({
            file: entry.value.file,
            error: errorsById.get(entry.id) ?? new Error(entry.message ?? "Upload failed."),
          });
        }
      }
      if (!isCurrentRun()) return;
      const lastUploaded = Array.from(uploadedById.values()).at(-1) ?? null;
      const uploadedHref = lastUploaded
        ? workspaceTargetHref(routeWorkspaceId, "library", lastUploaded.id, "item")
        : null;
      if (lastUploaded) {
        const refreshed = await collection.read({ tree: true, list: true, quiet: true });
        if (!isCurrentRun()) return;
        if (refreshed.error !== null) {
          const refreshFailed = t("upload.refreshFailed", {
            defaultValue:
              "File upload succeeded, but Library could not be refreshed. Reload to see the latest item.",
          });
          setError(refreshFailed);
          setUploadNotice(refreshFailed);
        } else if (isOriginRoute() && refreshed.tree) {
          const uploadedNode = libraryExplorerTreeNodes(refreshed.tree).find(
            (node) => node.target_id === lastUploaded.id,
          );
          setStoredExpandedNodeIds((current) =>
            nextExpandedNodeIds(current, {
              revealIds: [uploadedNode?.parent_id ?? null],
            }),
          );
        }
      }
      if (!isCurrentRun()) return;
      if (failures.length > 0) {
        reportUploadFailures(entries.length, failures);
      }
      // The uploaded item opens unless this screen deleted it meanwhile. An
      // item deleted with its folder before the tree ever listed it is not
      // known here; its route then reads it, finds it gone and says so.
      if (uploadedHref && lastUploaded && isOriginRoute() && !collection.wasRemoved(lastUploaded.id)) {
        navigate(uploadedHref, { replace: true });
      }
    } catch (exc) {
      if (!isCurrentRun()) return;
      const uploadError = libraryUploadError(exc, t("errors.upload"), routeWorkspaceId);
      setErrorActionLink(uploadError.settingsLink);
      setError(uploadError.message);
    } finally {
      if (uploadRunGenerationRef.current === runGeneration) {
        uploadQueueRef.current = null;
        setIsUploading(false);
      }
    }
  }

  function updateUploadEntry(
    id: string,
    status: UploadStatus,
    message?: string,
    retryable?: boolean,
    retryAfterSeconds?: number | null,
    retryAvailableAt?: number | null,
  ) {
    setUploadEntries((current) =>
      current.map((entry) =>
        entry.id === id
          ? {
              ...entry,
              status,
              message,
              retryable,
              retryAfterSeconds,
              retryAvailableAt,
            }
          : entry,
      ),
    );
  }

  function cancelUpload(id: string) {
    uploadQueueRef.current?.cancel(id);
  }

  function reportUploadFailures(
    totalCount: number,
    failures: { file: File; error: unknown }[],
  ) {
    const uploadErrors = failures.map(({ error }) =>
      libraryUploadError(error, t("errors.upload"), routeWorkspaceId),
    );
    setErrorActionLink(
      uploadErrors.find((entry) => entry.settingsLink)?.settingsLink ?? null,
    );
    setUploadNoticeActionLink(
      uploadErrors.find((entry) => entry.settingsLink)?.settingsLink ?? null,
    );
    if (totalCount === 1) {
      setUploadNotice(uploadErrors[0].message);
      return;
    }
    setUploadNotice(
      t("upload.partialFailure", {
        defaultValue:
          "Failed to upload {{failedCount}} of {{totalCount}} files. {{details}}",
        failedCount: failures.length,
        totalCount,
        details: failures
          .map(
            ({ file }, index) => `${file.name}: ${uploadErrors[index].message}`,
          )
          .join("; "),
      }),
    );
  }

  function handleDragOver(event: DragEvent<HTMLElement>) {
    if (!canUpload || !event.dataTransfer.types.includes("Files")) {
      return;
    }
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    setIsDragOver(true);
  }

  function handleDragLeave(event: DragEvent<HTMLElement>) {
    const nextTarget = event.relatedTarget;
    if (
      nextTarget instanceof Node &&
      event.currentTarget.contains(nextTarget)
    ) {
      return;
    }
    setIsDragOver(false);
  }

  function handleDrop(event: DragEvent<HTMLElement>) {
    if (!canUpload) {
      return;
    }
    event.preventDefault();
    setIsDragOver(false);
    const files = Array.from(event.dataTransfer.files ?? []);
    void uploadFiles(files);
  }

  function clearError() {
    setErrorActionLink(null);
    setError(null);
    setUploadNoticeActionLink(null);
    setUploadNotice(null);
  }

  // Applied to the latest expansion so a folder toggled while a request was
  // pending stays as the actor left it; storage is written only on a change.
  function setStoredExpandedNodeIds(update: (current: string[]) => string[]) {
    setExpandedNodeIds((current) => {
      const next = update(current);
      if (next !== current) {
        writeExpandedNodeIdsToStorage("library", next, routeWorkspaceId);
      }
      return next;
    });
  }

  useDocumentTitle(
    selectedDetail ? libraryItemDisplayTitle(selectedDetail) : null,
    " - ",
  );

  if (routeNotFound) {
    return <NotFoundScreen />;
  }
  if (
    !state ||
    state.workspaceId !== routeWorkspaceId ||
    collection.status.tree === "loading" ||
    (collection.items === null && collection.status.list === "loading")
  ) {
    return <RouteLoading label={t("loading")} />;
  }
  const workspaceId = state.workspaceId;
  const libraryPolicy = collection.policies.library;
  const uploadAccept = libraryUploadAccept(state.capabilities);
  const capabilitiesUnavailable =
    state.capabilities.capability_revision === "unavailable";
  const canUpload = canEdit && state.capabilities.formats.some((format) => format.upload);
  // Named once: the rail's "+" uses it to decide whether the new-item dialog
  // has a choice worth showing, and the dialog itself gates the folder branch
  // on the same policy.
  const canCreateLibraryFolder =
    canEdit && (libraryPolicy?.allow_user_folder_create ?? false);
  const detailFormatCapability = selectedDetail
    ? findLibraryFormatCapability(selectedDetail, state.capabilities)
    : null;
  const createItemRoute = Boolean(route?.create && route.section === "library" && route.suffix.endsWith("items/new"));
  const createFolderRoute = Boolean(route?.create && route.section === "library" && route.suffix.endsWith("folders/new"));
  const createParentId = searchParams.get("parent");
  const createDialogParent = createParentId
    ? libraryTree.find((node) => node.id === createParentId) ?? null
    : null;
  const createParentValid = !createParentId || Boolean(
    createDialogParent?.section === "library" && createDialogParent.can_have_children,
  );
  // F-5: folder destinations the new-folder dialog's location picker can target.
  const libraryFolderNodes = libraryTree.filter(
    (node) => node.can_have_children,
  );
  const treeTargetId = route?.targetKind === "artifact"
    ? selectedDetail?.id ?? null
    : requestedTargetId;
  const selectedNode = treeTargetId
    ? (libraryTree.find(
        (node) =>
          node.id === treeTargetId || node.target_id === treeTargetId,
      ) ?? null)
    : null;

  const indexPreviewNode = selectedNode?.node_kind === "folder"
    ? selectedNode
    : !requestedTargetId
      ? collection.tree?.find((node) =>
          node.section === "library" && isSemanticSectionRoot(node, "Library"),
        )
      : null;

  function pickFiles(parentNodeId: string | null = null) {
    uploadParentNodeIdRef.current = parentNodeId;
    fileInputRef.current?.click();
  }

  return (
    <>
      <WorkspaceLayout
        defaultInspectorOpen={false}
        inspectorLabel={t("layout.details")}
        layoutKey="library"
        leftLabel={t("layout.explorer")}
        left={({
          expandWidthLabel,
          expandWidthAtMax,
          onClose,
          onCloseDrawer,
          onExpandWidth,
        }) => (
          <TreeRail
            favoriteScope={auth?.user && state.workspaceId ? { actorId: auth.user.user_id, workspaceId: state.workspaceId } : undefined}
            title={t("libraryName")}
            accent="library"
            nodes={libraryTree}
            activeTargetId={selectedDetail?.id}
            activeNodeId={selectedNode?.id ?? null}
            expandedNodeIds={expandedNodeIds}
            forceActivePathExpanded={false}
            emptyLabel={t("treeEmpty")}
            hideSystemRootNodes
            expandWidthLabel={expandWidthLabel}
            expandWidthAtMax={expandWidthAtMax}
            creation={canEdit ? {
              folder: canCreateLibraryFolder ? createFolder : undefined,
              // The upload queue is on the page behind the mobile drawer.
              upload: canUpload
                ? (files, parentNodeId) => {
                    onCloseDrawer();
                    return uploadFiles(files, parentNodeId);
                  }
                : undefined,
              uploadAccept,
              typeOrder: LIBRARY_NEW_ITEM_TYPE_ORDER,
            } : undefined}
            onCopyNodeLink={copyTreeNodeLink}
            onDeleteNode={canEdit ? setDeleteNode : undefined}
            onDropNode={canEdit ? treeEdits.moveByDrop : undefined}
            onMoveNode={canEdit ? setMoveNode : undefined}
            onReorderNodeAt={canEdit ? treeEdits.reorderToAnchor : undefined}
            onRenameNode={canEdit ? setRenameNode : undefined}
            onClose={onClose}
            onExpandWidth={onExpandWidth}
            onExpandedNodeIdsChange={(nodeIds) => {
              setStoredExpandedNodeIds(() => nodeIds);
            }}
            onRefresh={() => {
              clearError();
              void collection.refreshFromRail();
            }}
            refreshing={collection.refreshing}
            onSelectTarget={(node) => {
              if (node.target_kind === "library_item" && node.target_id) {
                selectLibraryItem(node.target_id);
                return;
              }
              navigate(withWorkspaceQuery(
                workspaceTargetHref(routeWorkspaceId, "library", node.id, "folder"),
                searchParams,
              ), { replace: true });
            }}
          />
        )}
        main={
          <section
            className={`feature-main feature-main--reader library-main ${isDragOver ? "feature-main--drag-over" : ""}`}
            onDragLeave={handleDragLeave}
            onDragOver={handleDragOver}
            onDrop={handleDrop}
          >
            {canUpload ? (
              <input
                ref={fileInputRef}
                aria-label={t("upload.title")}
                hidden
                tabIndex={-1}
                type="file"
                accept={uploadAccept}
                multiple
                onChange={handleFileInputChange}
              />
            ) : null}
            {isDragOver ? (
              <div className="upload-drop-overlay" aria-hidden="true">
                <Upload size={32} />
                <span>{t("upload.drop")}</span>
              </div>
            ) : null}
            <Breadcrumbs
              items={targetBreadcrumbs({
                basePath: workspacePath(workspaceId, "library"),
                workspaceId,
                rootLabel: t("libraryName"),
                nodes: libraryTree,
                targetId: selectedDetail?.id,
                targetNodeId: selectedNode?.id,
                fallbackLabel: selectedDetail
                  ? libraryItemDisplayTitle(selectedDetail)
                  : undefined,
              })}
            />
            {!selectedDetail ? (
              <div className="feature-header">
                <div>
                  <p className="eyebrow">
                    {t("overview.eyebrow", { defaultValue: "Reference store" })}
                  </p>
                  <h1>{t("overview.title", { defaultValue: "Library" })}</h1>
                </div>
                <div className="feature-header-actions">
                  {canUpload && overviewItems.length > 0 ? (
                      <button
                        className="icon-button primary"
                        disabled={isUploading}
                        type="button"
                        onClick={() => pickFiles()}
                      >
                        <Upload size={16} aria-hidden="true" />
                        <span>
                          {isUploading
                            ? t("upload.uploading")
                            : t("upload.action")}
                        </span>
                      </button>
                  ) : null}
                </div>
              </div>
            ) : null}
            {capabilitiesUnavailable && canEdit ? (
              <StatusBanner
                tone="warning"
                action={
                  <button aria-label={t("upload.reloadCapabilities", {
                      defaultValue: "Reload policy",
                    })}
                    className="icon-button text-button"
                    onClick={reload}
                    type="button"
                  >
                    {t("shell:actions.refresh")}
                  </button>
                }
              >
                {t("upload.errors.capabilitiesUnavailable", {
                  defaultValue:
                    "Upload policy could not be verified. Upload is disabled until you retry.",
                })}
              </StatusBanner>
            ) : null}
            {error || itemUnavailableNotice || uploadNotice ? (
              <StatusBanner
                tone="warning"
                action={
                  (errorActionLink ?? uploadNoticeActionLink) ? (
                    <Link
                      className="icon-button text-button"
                      to={errorActionLink ?? uploadNoticeActionLink!}
                    >
                      {t("upload.openPolicySettings")}
                    </Link>
                  ) : undefined
                }
              >
                {error ?? itemUnavailableNotice ?? uploadNotice}
              </StatusBanner>
            ) : null}
            <UploadStatusRegion
              entries={uploadEntries}
              retryDisabled={isUploading}
              onCancel={cancelUpload}
              onRetry={retryUpload}
            />
            {!selectedDetail && indexPreviewNode ? (
              <TreeIndexPreview
                key={`${state.workspaceId}:${indexPreviewNode.id}`}
                loadIndexPreview={() =>
                  fetchTreeNodeIndexPreview(state.workspaceId, indexPreviewNode.id)
                }
                nodeId={indexPreviewNode.id}
                nodes={collection.tree ?? []}
                workspaceId={state.workspaceId}
              />
            ) : null}
            {/* A route naming an item shows its reader, once read; never the overview. */}
            {!selectedDetail && route?.targetKind !== "item" && route?.targetKind !== "artifact" ? (
              overviewItems.length === 0 ? (
                <LibraryList
                  activeId={null}
                  onSelect={selectLibraryItem}
                  workspaceId={routeWorkspaceId}
                  onUpload={
                    canUpload ? () => pickFiles() : undefined
                  }
                  items={[]}
                />
              ) : (
                <RecentItemsList
                  kind="library"
                  items={overviewItems.map((item) => ({
                    ...item,
                    // RecentItem.title is non-null; Library items can lack a
                    // title, so fall back to the uri (also shown as subtitle).
                    title: libraryItemDisplayTitle(item),
                    lifecycle_status:
                      libraryProcessingStatus(item) ?? item.lifecycle_status,
                  }))}
                  total={overviewTotal}
                  hasMore={overviewHasMore}
                  loading={collection.loadingMore}
                  onLoadMore={() => void collection.loadMore()}
                  onSelect={selectLibraryItem}
                  activeId={null}
                  headingLabel={t("panel.recentHeading", {
                    defaultValue: "Recent updates",
                  })}
                  emptyHeading={t("overview.empty", {
                    defaultValue: "No Library items yet",
                  })}
                  loadMoreLabel={t("overview.loadMore", {
                    defaultValue: "Load more",
                  })}
                  loadingMoreLabel={t("overview.loadingMore", {
                    defaultValue: "Loading…",
                  })}
                  noun={t("panel.items", {
                    count: overviewTotal ?? overviewItems.length,
                    defaultValue_one: "item",
                    defaultValue_other: "items",
                  })}
                  renderRow={(item, isActive) => (
                    <button
                      aria-pressed={isActive}
                      className={`entity-row selectable-row ${
                        isActive ? "active" : ""
                      }`}
                      key={item.id}
                      type="button"
                      onClick={() => selectLibraryItem(item.id)}
                    >
                      <BookOpen size={16} aria-hidden="true" />
                      <div>
                        <strong>{libraryItemDisplayTitle(item)}</strong>
                        {sourceSubtitle(item) ? <p>{sourceSubtitle(item)}</p> : null}
                      </div>
                      <span>{domainLabel("library", "connectorType", item.connector_type)}</span>
                      <StatusPill
                        status={libraryProcessingStatus(item) ?? item.lifecycle_status}
                        tone={libraryStatusTone(
                          libraryProcessingStatus(item) ?? item.lifecycle_status,
                        )}
                        label={domainLabel(
                          "library",
                          "processingStatus",
                          libraryProcessingStatus(item) ?? item.lifecycle_status,
                        )}
                        compact
                      />
                    </button>
                  )}
                />
              )
            ) : null}
            <LibraryReader
              canEdit={canEdit}
              canUpload={canUpload}
              capabilities={state.capabilities}
              detail={readerDetail}
              key={`${state.workspaceId}:${readerDetail?.id ?? "none"}:${readerDetail?.current_version?.id ?? "none"}`}
              workspaceId={state.workspaceId}
              previewKind={detailFormatCapability?.preview_kind ?? null}
              onConversionRetried={(retriedDetail) => {
                updateItemDetail(state.workspaceId, retriedDetail.id, (current) =>
                  current.current_version?.id === retriedDetail.current_version?.id
                    ? retriedDetail
                    : current,
                );
              }}
              onDelete={() => {
                if (selectedDetail) {
                  setDeleteItem(selectedDetail);
                }
              }}
              onVersionAdded={(updatedDetail) => {
                updateItemDetail(state.workspaceId, updatedDetail.id, () => updatedDetail);
              }}
            />
          </section>
        }
        inspector={
          readerDetail ? <LibraryInspector detail={readerDetail} /> : undefined
        }
      />
      {(createItemRoute || createFolderRoute) && canEdit && createParentValid ? (
        <NewItemDialog
          key={`${location.pathname}?${searchParams.toString()}`}
          canCreateFolder={libraryPolicy?.allow_user_folder_create ?? false}
          canCreatePage={false}
          canUpload={canUpload}
          typeOrder={LIBRARY_NEW_ITEM_TYPE_ORDER}
          uploadAccept={uploadAccept}
          initialItemType={createFolderRoute ? "folder" : "upload"}
          initialParentId={createParentId ?? ""}
          parentLabel={createDialogParent?.title ?? t("libraryName")}
          parentNodes={libraryFolderNodes}
          rootLabel={t("libraryName")}
          onClose={(reason) => {
            if (reason === "cancel" || createItemRoute) {
              navigate(withWorkspaceQuery(workspacePath(routeWorkspaceId, "library"), searchParams), { replace: true });
            }
          }}
          onPickFiles={(files, parentNodeId) =>
            uploadFiles(files, parentNodeId)
          }
          onSubmit={(input) =>
            createFolder({
              parentNodeId: input.parentNodeId,
              slug: input.slug,
              title: input.title,
            })
          }
        />
      ) : null}
      {renameNode ? (
        <RenameTreeNodeDialog
          node={renameNode}
          onClose={() => setRenameNode(null)}
          onSubmit={(displayName) =>
            treeEdits.rename(renameNode, displayName).then(() =>
              setRenameNode(null),
            )
          }
        />
      ) : null}
      {moveNode ? (
        <MoveTreeNodeDialog
          node={moveNode}
          targets={selectableMoveTargets(libraryTree, moveNode)}
          onClose={() => setMoveNode(null)}
          onSubmit={(parentNodeId, reason) =>
            treeEdits.moveToParent(moveNode, parentNodeId, reason).then(() =>
              setMoveNode(null),
            )
          }
        />
      ) : null}
      {deleteNode ? (
        <DeleteTreeNodeDialog
          node={deleteNode}
          onClose={() => setDeleteNode(null)}
          onSubmit={() =>
            deleteTreeNodeById(deleteNode).then(() => setDeleteNode(null))
          }
        />
      ) : null}
      {deleteItem ? (
        <LibraryDeleteDialog
          workspaceId={state.workspaceId}
          item={deleteItem}
          onClose={() => setDeleteItem(null)}
          onDeleted={() => {
            const deletedId = deleteItem.id;
            setDeleteItem(null);
            removeUnavailableItem(deletedId);
          }}
        />
      ) : null}
    </>
  );
}

// An upload:// handle is internal plumbing — a workspace UUID plus the file
// name already shown as the title. A web source keeps its URL, which tells the
// reader where the material came from. Uploads fall back to the format so the
// row keeps its second line (a one-line row broke the list's rhythm) without
// repeating the "Manual upload" connector already shown on the right.
function UploadStatusRegion({
  entries,
  retryDisabled,
  onCancel,
  onRetry,
}: {
  entries: UploadEntry[];
  retryDisabled: boolean;
  onCancel: (id: string) => void;
  onRetry: (id: string, retryClock: number) => void;
}) {
  const { t } = useTranslation("library");
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const nextAvailableAt = entries
      .map((entry) => entry.retryAvailableAt)
      .filter((value): value is number => typeof value === "number" && value > now)
      .sort((left, right) => left - right)[0];
    if (nextAvailableAt === undefined) return;
    const timer = window.setTimeout(
      () => setNow(Date.now()),
      Math.min(1_000, Math.max(1, nextAvailableAt - Date.now())),
    );
    return () => window.clearTimeout(timer);
  }, [entries, now]);
  if (entries.length === 0) return null;
  return (
    <section
      aria-label={t("upload.queue", { defaultValue: "Upload queue" })}
      aria-live="polite"
      aria-relevant="additions text"
      className="feature-section library-upload-queue"
    >
      <p className="library-upload-queue-title">
        {t("upload.queue", { defaultValue: "Upload queue" })}
      </p>
      <ul>
        {entries.map((entry) => (
          <li className="library-upload-row" key={entry.id}>
            <span className="library-upload-name">{entry.file.name}</span>{" "}
            <StatusPill
              compact
              status={entry.status}
              tone={libraryStatusTone(entry.status)}
              label={t(`upload.status.${entry.status}`, {
                defaultValue: entry.status,
              })}
            />
            <span className="library-upload-row-actions">
            {entry.status === "queued" || entry.status === "uploading" ? (
              <button
                className="text-button compact-button"
                type="button"
                onClick={() => onCancel(entry.id)}
              >
                {t("upload.cancel", { defaultValue: "Cancel" })}
              </button>
            ) : null}
            {((entry.status === "failed" && entry.retryable === true) ||
            entry.status === "cancelled" ||
            entry.status === "outcome-unknown") ? (
              <button
                aria-label={t("upload.retryAriaLabel", {
                  defaultValue: "Retry upload for {{name}}",
                  name: entry.file.name,
                })}
                aria-describedby={libraryUploadRetryDelaySeconds(entry, now) > 0
                  ? `library-upload-retry-${entry.id}`
                  : undefined}
                className="text-button compact-button"
                type="button"
                disabled={
                  retryDisabled || libraryUploadRetryDelaySeconds(entry, now) > 0
                }
                onClick={() => onRetry(entry.id, now)}
              >
                {t("shell:actions.retry")}
              </button>
            ) : null}
            {entry.status === "failed" &&
            entry.retryable === true &&
            libraryUploadRetryDelaySeconds(entry, now) > 0 ? (
              <span
                className="library-upload-retry-after"
                id={`library-upload-retry-${entry.id}`}
              >
                {t("upload.retryAfter", {
                  seconds: libraryUploadRetryDelaySeconds(entry, now),
                  defaultValue: "Try again in {{seconds}} seconds.",
                })}
              </span>
            ) : null}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function sourceSubtitle(item: {
  title?: string | null;
  uri: string;
  format_hint: string;
}) {
  if (item.uri.startsWith("upload://")) {
    return domainLabel("library", "format", item.format_hint);
  }
  return item.uri;
}

function libraryItemDisplayTitle(item: {
  title?: string | null;
  uri: string;
  format_hint: string;
}) {
  if (item.title) return item.title;
  if (!item.uri.startsWith("upload://")) return item.uri;
  return domainLabel("library", "format", item.format_hint);
}

function LibraryDeleteDialog({
  workspaceId,
  item,
  onClose,
  onDeleted,
}: {
  workspaceId: string;
  item: LibraryItemDetail;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const [references, setReferences] = useState<LibraryItemReference[] | null>(
    null,
  );
  const { t } = useTranslation("library");
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    listLibraryItemReferences(workspaceId, item.id)
      .then((refs) => {
        if (!cancelled) {
          setReferences(refs);
        }
      })
      .catch((exc) => {
        if (!cancelled) {
          setError(libraryErrorMessage(
            exc,
            t("deleteDialog.errors.loadReferences"),
          ));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [item.id, t, workspaceId]);

  const referenced = (references?.length ?? 0) > 0;
  const title = libraryItemDisplayTitle(item);

  function requestClose() {
    if (!deleting) {
      onClose();
    }
  }

  async function confirmDelete() {
    setDeleting(true);
    setError(null);
    try {
      await deleteLibraryItem(workspaceId, item.id);
      onDeleted();
    } catch (exc) {
      setError(libraryErrorMessage(exc, t("deleteDialog.errors.delete")));
      setDeleting(false);
    }
  }

  return (
    <ConfirmDialog
      busy={deleting}
      busyLabel={t("deleteDialog.deleting", { defaultValue: "Deleting" })}
      closeLabel={t("deleteDialog.closeDialog", {
        defaultValue: "Close delete dialog",
      })}
      confirmDisabled={references === null}
      confirmLabel={t("shell:actions.delete")}
      error={error}
      labelledBy="delete-item-title"
      onCancel={requestClose}
      onConfirm={() => void confirmDelete()}
      title={t("deleteDialog.title", {
        defaultValue: "Delete {{title}}",
        title,
      })}
      tone="danger"
    >
      {references === null && !error ? (
        <p className="feature-subtitle">
          {t("deleteDialog.checking", {
            defaultValue: "Checking references…",
          })}
        </p>
      ) : referenced ? (
        <>
          <StatusBanner tone="warning">
            {references!.length === 1
              ? t("deleteDialog.referenced_one", {
                  defaultValue:
                    "1 page cites this item. Deleting it leaves a deleted-item marker on that page and notifies reviewers.",
                })
              : t("deleteDialog.referenced_other", {
                  count: references!.length,
                  defaultValue:
                    "{{count}} pages cite this item. Deleting it leaves deleted-item markers on those pages and notifies reviewers.",
                })}
          </StatusBanner>
          <ul className="library-reference-list">
            {references!.map((reference) => (
              <li key={reference.id}>
                <Link to={contextPageHref(workspaceId, reference.id)}>
                  {reference.title ?? reference.slug}
                </Link>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="feature-subtitle">
          {t("deleteDialog.unreferenced", {
            defaultValue:
              "This permanently deletes the item and all its versions. This cannot be undone.",
          })}
        </p>
      )}
    </ConfirmDialog>
  );
}

function libraryErrorMessage(exc: unknown, fallback: string) {
  return exc instanceof ApiError || exc instanceof LibraryUploadValidationError
    ? exc.message
    : fallback;
}

class LibraryUploadValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "LibraryUploadValidationError";
  }
}

function libraryUploadError(exc: unknown, fallback: string, workspaceId: string) {
  if (
    exc instanceof ApiError &&
    (exc.body.error_code === "library_upload_too_large" ||
      exc.body.error_code === "too_large")
  ) {
    return {
      message: exc.message,
      settingsLink: exc.body.settings_link ?? `${workspacePath(workspaceId, "settings")}?section=library`,
    };
  }
  return {
    message: libraryErrorMessage(exc, fallback),
    settingsLink: null,
  };
}

function LibraryList({
  items,
  activeId,
  onSelect,
  onUpload,
  workspaceId,
}: {
  items: LibraryItemSummary[];
  activeId: string | null;
  onSelect: (libraryItemId: string) => void;
  onUpload?: () => void;
  workspaceId: string;
}) {
  const { t } = useTranslation("library");
  if (items.length === 0) {
    return (
      <div className="empty-state empty-state-rich">
        <BookOpen size={22} aria-hidden="true" />
        <h2>{t("overview.empty", { defaultValue: "No Library items yet" })}</h2>
        <p>
          {t("overview.emptyDescription", {
            defaultValue:
              "Library stores trusted source material that Context pages and Ask answers should cite.",
          })}
        </p>
        <WorkspaceFirstUseChecklist nextStep="library" />
        <div className="empty-state-actions">
          {onUpload ? (
            <button
              className="icon-button primary"
              type="button"
              onClick={onUpload}
            >
              {t("overview.addFirst", {
                defaultValue: "Add first Library item",
              })}
            </button>
          ) : null}
          <Link className="icon-button text-button" to={workspacePath(workspaceId, "context")}>
            {t("overview.openContext", { defaultValue: "Open Context" })}
          </Link>
        </div>
      </div>
    );
  }
  const countLabel = t("panel.items", {
    count: items.length,
    defaultValue_one: "item",
    defaultValue_other: "items",
  });
  return (
    <section className="feature-section">
      <ListPanelHeader
        title={t("panel.itemsHeading", { defaultValue: "Items" })}
        count={items.length}
        unit={countLabel}
      />
      <div className="entity-list">
        {items.map((item) => (
          <button
            aria-pressed={item.id === activeId}
            className={`entity-row selectable-row ${
              item.id === activeId ? "active" : ""
            }`}
            key={item.id}
            type="button"
            onClick={() => onSelect(item.id)}
          >
            <BookOpen size={16} aria-hidden="true" />
            <div>
              <strong>{libraryItemDisplayTitle(item)}</strong>
              {sourceSubtitle(item) ? <p>{sourceSubtitle(item)}</p> : null}
            </div>
            <span>{domainLabel("library", "connectorType", item.connector_type)}</span>
            <StatusPill
              status={libraryProcessingStatus(item) ?? item.lifecycle_status}
              tone={libraryStatusTone(
                libraryProcessingStatus(item) ?? item.lifecycle_status,
              )}
              label={domainLabel(
                "library",
                "processingStatus",
                libraryProcessingStatus(item) ?? item.lifecycle_status,
              )}
              compact
            />
          </button>
        ))}
      </div>
    </section>
  );
}

function LibraryReader({
  canEdit,
  canUpload,
  capabilities,
  detail,
  onConversionRetried,
  onDelete,
  onVersionAdded,
  previewKind,
  workspaceId,
}: {
  canEdit: boolean;
  canUpload: boolean;
  capabilities: LibraryCapabilities;
  detail: LibraryItemDetail | null;
  onConversionRetried: (detail: LibraryItemDetail) => void;
  onDelete: () => void;
  onVersionAdded: (detail: LibraryItemDetail) => void;
  previewKind: string | null;
  workspaceId: string;
}) {
  const { t } = useTranslation("library");
  const [tab, setTab] = useState<"view" | "history" | "activity">("view");
  const [editingMarkdown, setEditingMarkdown] = useState(false);
  const [previewRefresh, setPreviewRefresh] = useState(0);
  const [conversionRetryStatus, setConversionRetryStatus] = useState<
    "idle" | "retrying" | "failed"
  >("idle");
  const [conversionRetryError, setConversionRetryError] = useState<string | null>(null);
  const editableVersionId = editableLibraryMarkdownVersionId(detail);
  // D-9/§3-H: the editable version is only ever the item's actual latest
  // version now (doc §3-D removed History's past-version preview, so there
  // is no other version screen to diverge from).
  const currentVersionId = detail
    ? (detail.current_version?.id ?? detail.current_version_id ?? null)
    : null;
  const canEditCurrentVersion =
    editableVersionId !== null && editableVersionId === currentVersionId;
  const originalUrl = detail ? libraryOriginalUrl(detail) : null;
  useEffect(() => {
    setTab("view");
    setEditingMarkdown(false);
    setPreviewRefresh(0);
  }, [detail?.id]);
  useEffect(() => {
    setConversionRetryStatus("idle");
    setConversionRetryError(null);
  }, [detail?.current_version?.id, detail?.id]);
  useEffect(() => {
    setEditingMarkdown(false);
  }, [editableVersionId]);
  if (!detail) {
    return null;
  }
  const retryableConversionVersion =
    canEdit && detail.current_version?.conversion?.retryable
      ? detail.current_version
      : null;
  // §3-D: Library always displays the latest version, so this is simply the
  // current version's own conversion-lifecycle status -- no more "only when
  // the displayed version happens to be current" gate.
  const displayedConversionStatusKey = currentVersionStatusKey(detail);
  async function retryConversion() {
    if (!retryableConversionVersion || conversionRetryStatus === "retrying") {
      return;
    }
    setConversionRetryStatus("retrying");
    setConversionRetryError(null);
    try {
      const retriedDetail = await retryLibraryConversion(
        workspaceId,
        retryableConversionVersion.id,
      );
      onConversionRetried(retriedDetail);
      setConversionRetryStatus("idle");
    } catch (caught) {
      setConversionRetryStatus("failed");
      setConversionRetryError(
        caught instanceof ApiError
          ? caught.displayMessage
          : t("reader.retryConversionFailed", {
              defaultValue: "Document conversion could not be retried.",
            }),
      );
    }
  }
  const hasTrailingActions =
    Boolean(originalUrl) || canEdit || Boolean(canEdit && editableVersionId);
  // Retry lives in the conversion banner inside the view panel (merge of
  // fix/Epic-1/Lint-Library), not here: the banner already states the
  // conversion status it belongs to, and a second copy in the heading row
  // rendered the same button twice whenever a conversion was retryable.
  const readerActions = hasTrailingActions ? (
    <div className="library-reader-actions">
      {canEdit && canEditCurrentVersion && !editingMarkdown ? (
        <button
          className="icon-button text-button library-reader-edit-action"
          type="button"
          onClick={() => {
            setTab("view");
            setEditingMarkdown(true);
          }}
        >
          <Pencil size={16} aria-hidden="true" />
          <span>{t("reader.edit", { defaultValue: "Edit Markdown" })}</span>
        </button>
      ) : null}
      {canUpload ? (
        <LibraryAddVersionAction
          capabilities={capabilities}
          detail={detail}
          workspaceId={workspaceId}
          onVersionAdded={onVersionAdded}
        />
      ) : null}
      {originalUrl ? (
        <LibraryOriginalDownloadAction
          detail={detail}
          originalUrl={originalUrl}
        />
      ) : null}
      {canEdit ? (
        <button
          aria-label={t("shell:actions.delete")}
          className="icon-button danger library-delete-action library-reader-delete-action"
          type="button"
          onClick={onDelete}
        >
          <Trash2 size={16} aria-hidden="true" />
          <span>{t("shell:actions.delete")}</span>
        </button>
      ) : null}
    </div>
  ) : null;
  return (
    <section className="feature-section detail-section library-reader-detail">
      <div className="detail-heading">
        <div>
          <h2>{libraryItemDisplayTitle(detail)}</h2>
        </div>
        {readerActions ? (
          <div className="detail-heading-actions">{readerActions}</div>
        ) : null}
      </div>
      <div className="reader-meta-row">
        <span className="reader-chip">
          {domainLabel("library", "connectorType", detail.connector_type)}
        </span>
        <span className="reader-chip">
          {domainLabel("library", "format", detail.format_hint)}
        </span>
        <span>v{detail.current_version?.version_no ?? "none"}</span>
        <StatusPill
          status={libraryProcessingStatus(detail) ?? detail.lifecycle_status}
          tone={libraryStatusTone(
            libraryProcessingStatus(detail) ?? detail.lifecycle_status,
          )}
          label={domainLabel(
            "library",
            "processingStatus",
            libraryProcessingStatus(detail) ?? detail.lifecycle_status,
          )}
          compact
        />
        <time
          className="reader-meta-date"
          dateTime={detail.updated_at}
          title={formatVersionTimestamp(detail.updated_at, "long")}
        >
          {t("reader.updated", {
            value: formatVersionTimestamp(detail.updated_at),
          })}
        </time>
      </div>
      <ReaderTabs
        accent="library"
        active={tab}
        ariaLabel={t("reader.ariaLabel")}
        idBase="library-reader"
        onChange={setTab}
        tabs={[
          { key: "view", label: t("reader.tabs.view") },
          {
            key: "history",
            label: t("reader.tabs.history"),
            count: detail.versions.length,
          },
          { key: "activity", label: t("reader.tabs.activity") },
        ]}
      />
      {tab === "view" ? (
        <div
          id="library-reader-panel-view"
          role="tabpanel"
          aria-labelledby="library-reader-tab-view"
          tabIndex={0}
        >
          {editingMarkdown && editableVersionId ? (
            <LibrarySemanticMarkdownEditor
              onCancel={() => setEditingMarkdown(false)}
              onSaved={() => setPreviewRefresh((current) => current + 1)}
              versionId={editableVersionId}
              workspaceId={workspaceId}
            />
          ) : (
            <>
              {displayedConversionStatusKey ? (
                <div
                  className="library-preview-notice library-preview-conversion-banner"
                  role="status"
                >
                  <p>{t(displayedConversionStatusKey)}</p>
                  {retryableConversionVersion ? (
                    <div className="library-preview-state-actions">
                      <button aria-label={t("reader.retryConversion", {
                                defaultValue: "Retry conversion",
                              })}
                        aria-busy={conversionRetryStatus === "retrying"}
                        className="icon-button text-button"
                        disabled={conversionRetryStatus === "retrying"}
                        type="button"
                        onClick={() => void retryConversion()}
                      >
                        <RefreshCw size={16} aria-hidden="true" />
                        <span>
                          {conversionRetryStatus === "retrying"
                            ? t("reader.retryingConversion", {
                                defaultValue: "Retrying conversion…",
                              })
                            : t("shell:actions.retry")}
                        </span>
                      </button>
                      {conversionRetryError ? (
                        <span
                          className="library-reader-conversion-retry-error"
                          role="alert"
                        >
                          {conversionRetryError}
                        </span>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ) : null}
              <PreviewPane
                key={`${detail.id}:${previewRefresh}`}
                detail={detail}
                legacyPreviewKind={previewKind}
                workspaceId={workspaceId}
              />
            </>
          )}
        </div>
      ) : null}
      {tab === "history" ? (
        <div
          id="library-reader-panel-history"
          role="tabpanel"
          aria-labelledby="library-reader-tab-history"
          tabIndex={0}
        >
          <LibraryHistory detail={detail} />
        </div>
      ) : null}
      {/* No in-app reader for this one yet. The tab stays reachable and says
          where the data lives instead of rendering dimmed -- a native
          `disabled` button leaves the tab ring, so its `title` was unreachable
          by keyboard and unrendered by browsers. */}
      {tab === "activity" ? (
        <div
          className="wiki-empty"
          id="library-reader-panel-activity"
          role="tabpanel"
          aria-labelledby="library-reader-tab-activity"
          tabIndex={0}
        >
          {t("reader.noActivity", {
            defaultValue:
              "No per-source activity stream yet. Uploads and revisions are under History, and the workspace feed lives on the Activity page.",
          })}
        </div>
      ) : null}
    </section>
  );
}

function isBrowserReadableSourceUrl(value: string) {
  const trimmed = value.trim();
  return (
    !trimmed.startsWith("upload://") &&
    (/^https?:\/\//i.test(trimmed) ||
      trimmed.startsWith("/") ||
      trimmed.startsWith("blob:"))
  );
}

/**
 * P10.2: uploads a new version onto the CURRENT item via the explicit
 * add-a-version command (never the create-new-item upload) -- see
 * `addLibraryItemVersion` in shared/api/library.ts. The server always makes
 * the accepted version the item's new current_version, so the caller only
 * needs to swap in the returned detail.
 */
function LibraryAddVersionAction({
  capabilities,
  detail,
  workspaceId,
  onVersionAdded,
}: {
  capabilities: LibraryCapabilities;
  detail: LibraryItemDetail;
  workspaceId: string;
  onVersionAdded: (detail: LibraryItemDetail) => void;
}) {
  const { t } = useTranslation("library");
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [status, setStatus] = useState<"idle" | "uploading" | "failed">("idle");
  const [error, setError] = useState<string | null>(null);
  const [errorActionLink, setErrorActionLink] = useState<string | null>(null);
  const uploadAccept = libraryUploadAccept(capabilities);

  useEffect(() => {
    setStatus("idle");
    setError(null);
    setErrorActionLink(null);
  }, [detail.id]);

  async function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0] ?? null;
    event.currentTarget.value = "";
    if (!file) {
      return;
    }
    const validationError = validateLibraryUploadFile(file, capabilities, t);
    if (validationError) {
      setStatus("failed");
      setError(validationError);
      setErrorActionLink(null);
      return;
    }
    setStatus("uploading");
    setError(null);
    setErrorActionLink(null);
    try {
      const updated = await addLibraryItemVersion(workspaceId, detail.id, file, {
        operationId: createUuidV4(),
      });
      setStatus("idle");
      onVersionAdded(updated);
    } catch (exc) {
      const uploadError = libraryUploadError(exc, t("errors.upload"), workspaceId);
      setStatus("failed");
      setError(uploadError.message);
      setErrorActionLink(uploadError.settingsLink);
    }
  }

  const label = status === "uploading"
    ? t("reader.addingVersion", { defaultValue: "Uploading new version…" })
    : t("reader.addVersion", { defaultValue: "Upload new version" });

  return (
    <div className="library-reader-add-version-action">
      <input
        ref={fileInputRef}
        aria-label={label}
        hidden
        tabIndex={-1}
        type="file"
        accept={uploadAccept}
        onChange={(event) => void handleFileChange(event)}
      />
      <button
        aria-busy={status === "uploading"}
        className="icon-button text-button"
        disabled={status === "uploading"}
        type="button"
        onClick={() => fileInputRef.current?.click()}
      >
        <Upload size={16} aria-hidden="true" />
        <span>{label}</span>
      </button>
      {error ? (
        <span className="library-reader-add-version-error" role="alert">
          {error}{" "}
          {errorActionLink ? (
            <Link to={errorActionLink}>
              {t("upload.openPolicySettings")}
            </Link>
          ) : null}
        </span>
      ) : null}
    </div>
  );
}

function LibraryOriginalDownloadAction({
  compactLabel,
  detail,
  downloadingLabel,
  label,
  originalUrl,
}: {
  /** History rows: the short visible label, shown like every other History
   * action (icon alone on narrow screens). The accessible name stays `label`. */
  compactLabel?: string;
  detail: LibraryItemDetail;
  /** Overrides the default "Download original file" / "Downloading…" pair --
   * e.g. History's per-row action names the specific version instead. */
  downloadingLabel?: string;
  label?: string;
  originalUrl: string;
}) {
  const { t } = useTranslation("library");
  const downloadControllerRef = useRef<AbortController | null>(null);
  const [status, setStatus] = useState<"idle" | "downloading" | "failed">("idle");
  const [error, setError] = useState<string | null>(null);
  const protectedOriginalUrl = isProtectedLibraryOriginalUrl(originalUrl)
    ? originalUrl
    : null;
  const requiresOriginalWarning = libraryOriginalRequiresWarning(detail.format_hint);

  function confirmOriginalDownload() {
    return !requiresOriginalWarning || window.confirm(
      t("reader.potentiallyActiveOriginalDownloadWarning", {
        defaultValue:
          "dtxWiki does not execute this file during preview, but the original may contain active content that another application can run after download. Download only if you trust the file.",
      }),
    );
  }

  useEffect(() => {
    setStatus("idle");
    setError(null);
    return () => downloadControllerRef.current?.abort();
  }, [detail.id, originalUrl]);

  async function downloadOriginal() {
    if (!protectedOriginalUrl || status === "downloading") return;
    if (!confirmOriginalDownload()) return;
    downloadControllerRef.current?.abort();
    const controller = new AbortController();
    downloadControllerRef.current = controller;
    setStatus("downloading");
    setError(null);
    try {
      const download = await fetchLibraryOriginal(
        protectedOriginalUrl,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      const objectUrl = URL.createObjectURL(download.blob);
      const anchor = document.createElement("a");
      try {
        anchor.href = objectUrl;
        anchor.download = download.filename ?? "library-original";
        anchor.hidden = true;
        document.body.append(anchor);
        anchor.click();
      } finally {
        anchor.remove();
        URL.revokeObjectURL(objectUrl);
      }
      setStatus("idle");
    } catch (caught) {
      if (controller.signal.aborted || isAbortError(caught)) return;
      setStatus("failed");
      setError(
        caught instanceof ApiError
          ? caught.displayMessage
          : t("reader.downloadFailed", {
              defaultValue: "The original file could not be downloaded. Please try again.",
            }),
      );
    } finally {
      if (downloadControllerRef.current === controller) {
        downloadControllerRef.current = null;
      }
    }
  }

  const resolvedLabel = status === "downloading"
    ? downloadingLabel ?? t("reader.downloadingOriginal", { defaultValue: "Downloading original file…" })
    : label ?? t("reader.downloadOriginal", { defaultValue: "Download original file" });
  // The History-row form takes exactly HistoryActionButton's classes, so it
  // sizes and collapses like every other History action rather than like the
  // reader toolbar's 44px download button.
  const triggerClassName = compactLabel
    ? "text-button compact-button history-action"
    : "icon-button text-button";
  const triggerContent = (
    <>
      <Download
        aria-hidden="true"
        className={compactLabel ? "history-action-icon" : undefined}
        size={16}
      />
      <span className={compactLabel ? "history-action-label" : undefined}>
        {compactLabel && status !== "downloading" ? compactLabel : resolvedLabel}
      </span>
    </>
  );

  return (
    <div className="library-reader-download-action">
      {protectedOriginalUrl ? (
        <button
          aria-busy={status === "downloading"}
          aria-label={resolvedLabel}
          className={triggerClassName}
          disabled={status === "downloading"}
          onClick={() => void downloadOriginal()}
          title={compactLabel ? resolvedLabel : undefined}
          type="button"
        >
          {triggerContent}
        </button>
      ) : (
        <a
          aria-label={resolvedLabel}
          className={triggerClassName}
          download
          href={originalUrl}
          onClick={(event) => {
            if (!confirmOriginalDownload()) event.preventDefault();
          }}
          rel="noreferrer"
          title={compactLabel ? resolvedLabel : undefined}
        >
          {triggerContent}
        </a>
      )}
      {error ? (
        <span className="library-reader-download-error" role="alert">
          {error}
        </span>
      ) : null}
    </div>
  );
}

function libraryUploadRetryDelaySeconds(entry: UploadEntry, now: number) {
  if (!entry.retryAvailableAt) return 0;
  const remaining = Math.max(
    0,
    Math.ceil((entry.retryAvailableAt - now) / 1_000),
  );
  return entry.retryAfterSeconds === null || entry.retryAfterSeconds === undefined
    ? remaining
    : Math.min(entry.retryAfterSeconds, remaining);
}

function libraryUploadRetryMetadata(exc: unknown) {
  if (exc instanceof LibraryUploadApiError) {
    return {
      retryable: exc.retryable,
      retryAfterSeconds: exc.retryAfterSeconds,
      retryAvailableAt: exc.retryAfterSeconds === null
        ? null
        : Date.now() + exc.retryAfterSeconds * 1_000,
    };
  }
  return {
    retryable: exc instanceof TypeError,
    retryAfterSeconds: null,
    retryAvailableAt: null,
  };
}

// Doc §3-D: History rows show metadata only -- no whole-row "preview this
// version" click, and no History-driven version selection anywhere in the
// reader. A row is a plain container (never itself interactive) so it can
// hold its own independent download button without nesting one interactive
// control inside another. Library has no version diff, so unlike Context and
// Agent a row offers no Changes action; the lane graph and card are the same.
function LibraryHistory({ detail }: { detail: LibraryItemDetail }) {
  const { t } = useTranslation("library");
  const historyGraph = useMemo(
    () =>
      buildHistoryGraph(libraryHistoryNodes(detail.versions), {
        headCandidateIds: [detail.current_version?.id],
        complete: true,
      }),
    [detail.current_version?.id, detail.versions],
  );
  if (detail.versions.length === 0) {
    return (
      <div className="wiki-empty">
        {translate("context:inspector.noVersionHistory", "No history yet.")}
      </div>
    );
  }
  return (
    <HistoryGraphList
      accent="library"
      graph={historyGraph}
      renderCard={(row) => {
        const version = row.entry;
        return (
          <HistoryCard
            actions={
              version.original_download_available && version.original_url ? (
                <LibraryOriginalDownloadAction
                  compactLabel={t("reader.history.downloadShort", {
                    defaultValue: "Download",
                  })}
                  detail={detail}
                  downloadingLabel={t("reader.history.downloadingVersion", {
                    defaultValue: "Downloading this version…",
                  })}
                  label={t("reader.history.downloadVersion", {
                    defaultValue: "Download this version",
                  })}
                  originalUrl={version.original_url}
                />
              ) : (
                <span className="history-card-unavailable">
                  {t("reader.history.sourceUnavailable", {
                    defaultValue: "The original file is no longer retained.",
                  })}
                </span>
              )
            }
            author={
              <span className="history-card-meta">
                <span title={version.content_hash}>
                  {version.content_hash.slice(0, 12)}
                </span>
                <time
                  dateTime={version.created_at}
                  title={formatVersionTimestamp(version.created_at, "long")}
                >
                  {formatVersionTimestamp(version.created_at)}
                </time>
              </span>
            }
            description={libraryVersionHistorySummary(version, t)}
            row={row}
            status={
              <StatusPill
                status={version.processing_status}
                tone={libraryStatusTone(version.processing_status)}
                label={domainLabel(
                  "library",
                  "processingStatus",
                  version.processing_status,
                )}
                compact
              />
            }
          />
        );
      }}
      rowView={(row) => ({
        ariaCurrent:
          detail.current_version?.id === row.node.id ? "page" : undefined,
        tone: row.entry.processing_status === "ready" ? "published" : "draft",
      })}
    />
  );
}

function libraryVersionHistorySummary(
  version: LibraryItemDetail["versions"][number],
  t: TFunction,
) {
  const reason = version.conversion?.reason;
  if (reason === "document_conversion_failed" || version.processing_status === "failed") {
    return t("reader.history.conversionFailed");
  }
  if (reason === "document_conversion_timed_out" || version.processing_status === "timed_out") {
    return t("reader.history.conversionTimedOut");
  }
  if (
    reason === "document_conversion_unavailable" ||
    version.processing_status === "stored_unconverted"
  ) {
    return t("reader.history.originalStored");
  }
  if (["pending", "queued", "converting", "projecting"].includes(
    version.processing_status,
  )) {
    return t("reader.history.conversionInProgress");
  }
  if (version.processing_status === "ready_partial") {
    return t("reader.history.conversionReadyPartial");
  }
  if (
    version.processing_status === "ready" ||
    version.processing_status === "completed"
  ) {
    return t("reader.history.conversionReady");
  }
  return t("reader.history.sourceVersion");
}

function LibraryInspector({ detail }: { detail: LibraryItemDetail | null }) {
  const { t } = useTranslation("library");
  if (!detail) {
    return (
      <div className="inspector-empty">
        <h2>{t("inspector.emptyTitle")}</h2>
        <p>{t("inspector.emptyBody")}</p>
      </div>
    );
  }
  const artifacts = readyLibraryArtifacts(detail);

  return (
    <div className="inspector-stack">
      <section className="inspector-section">
        <header>
          <span>{t("inspector.trust")}</span>
        </header>
        <div className="trust-anchor">
          <span className={`trust-badge trust-${detail.trust_level}`}>
            {domainLabel("library", "trustLevel", detail.trust_level)}
          </span>
          <div>
            <strong>{libraryItemDisplayTitle(detail)}</strong>
            <p>{domainLabel("library", "lifecycleStatus", detail.lifecycle_status)}</p>
          </div>
        </div>
      </section>
      <section className="inspector-section">
        <header>
          <span>{t("inspector.versions")}</span>
          <span>{detail.versions.length}</span>
        </header>
        <dl>
          <div className="version-row">
            <dt>{t("inspector.current")}</dt>
            <dd>
              {detail.current_version
                ? `v${detail.current_version.version_no}`
                : t("inspector.none")}
            </dd>
          </div>
          <div className="version-row">
            <dt>{t("inspector.status")}</dt>
            <dd>
              {domainLabel(
                "library",
                "processingStatus",
                detail.current_version?.processing_status ??
                  detail.lifecycle_status,
              )}
            </dd>
          </div>
          <div className="version-row">
            <dt>{t("inspector.updated")}</dt>
            <dd>{formatVersionTimestamp(detail.updated_at)}</dd>
          </div>
        </dl>
      </section>
      <section className="inspector-section">
        <header>
          <span>{t("inspector.artifacts")}</span>
          <span>{artifacts.length}</span>
        </header>
        <div className="artifact-list">
          {artifacts.length === 0 ? (
            <div className="wiki-empty">{t("inspector.noArtifacts")}</div>
          ) : (
            artifacts.map((artifact) => (
              <div className="artifact-row" key={artifact.id}>
                <FileArchive size={16} aria-hidden="true" />
                <div>
                  <strong>{domainLabel("library", "artifactType", artifact.artifact_type)}</strong>
                  <p>
                    {artifact.extraction_method
                      ? domainLabel(
                          "library",
                          "extractionMethod",
                          artifact.extraction_method,
                        )
                      : formatVersionTimestamp(artifact.created_at)}
                  </p>
                </div>
                <FileText size={15} aria-hidden="true" />
              </div>
            ))
          )}
        </div>
      </section>
      <ArtifactChatsSection
        resourceId={detail.id}
        resourceKind="library_item"
      />
    </div>
  );
}

function readyLibraryArtifacts(detail: LibraryItemDetail) {
  const readyVersion = readyLibraryVersion(detail);
  if (!readyVersion) return [];
  return detail.artifacts.filter(
    (artifact) => artifact.library_item_version_id === readyVersion.id,
  );
}

function editableLibraryMarkdownVersionId(detail: LibraryItemDetail | null) {
  if (!detail) return null;
  const version = readyLibraryVersion(detail);
  if (!version?.selected_conversion_attempt_id) return null;
  const hasCanonicalMarkdown = readyLibraryArtifacts(detail).some(
    (artifact) =>
      artifact.role === "markdown" &&
      artifact.media_type === "text/markdown" &&
      artifact.is_complete !== false &&
      artifact.index_text !== null &&
      artifact.index_text !== undefined,
  );
  return hasCanonicalMarkdown ? version.id : null;
}

function readyLibraryVersion(detail: LibraryItemDetail) {
  if (detail.current_ready_version) return detail.current_ready_version;
  if (detail.current_ready_version_id !== undefined) {
    return detail.current_ready_version_id
      ? detail.versions.find(
          (version) => version.id === detail.current_ready_version_id,
        ) ?? null
      : null;
  }
  return detail.current_version;
}

/**
 * P4.4: the download action must target the exact version the Preview pane
 * is displaying -- never a separately-guessed candidate (a stale
 * `readyLibraryVersion`, the item-level `original_url`, or the raw
 * connector `uri`) that could silently point at a different version than
 * what's on screen. §3-D: that's always the latest version now -- History's
 * past-version preview and its `selectedVersionId` are gone (a version's
 * *own* download button lives on its History row instead, gated on the
 * server-authoritative `original_download_available`, not this function).
 */
function libraryOriginalUrl(detail: LibraryItemDetail) {
  const versionId = previewVersionId(detail);
  if (!versionId) {
    return null;
  }
  const version =
    detail.current_version?.id === versionId
      ? detail.current_version
      : (detail.versions.find((candidate) => candidate.id === versionId) ??
        null);
  const originalUrl = version?.original_url;
  return originalUrl && isBrowserReadableSourceUrl(originalUrl)
    ? originalUrl
    : null;
}

function updateLibraryItemSummaries(
  items: LibraryItemSummary[],
  detail: LibraryItemDetail,
) {
  let changed = false;
  const updated = items.map((item) => {
    if (item.id !== detail.id) {
      return item;
    }
    if (
      item.current_version_id === detail.current_version_id &&
      item.processing_status === detail.processing_status &&
      item.updated_at === detail.updated_at
    ) {
      return item;
    }
    changed = true;
    return {
      ...item,
      current_version_id: detail.current_version_id,
      processing_status: detail.processing_status,
      updated_at: detail.updated_at,
    };
  });
  return changed ? updated : items;
}

function libraryProcessingStatus(
  item: LibraryItemSummary | LibraryItemDetail,
) {
  if ("current_version" in item) {
    const detailStatus = item.current_version?.processing_status;
    if (detailStatus) return detailStatus;
  }
  if (item.processing_status) return item.processing_status;
  if (typeof item.processing === "string") return item.processing;
  if (item.processing && typeof item.processing.status === "string") {
    return item.processing.status;
  }
  return null;
}

function isPollingStatus(status: string | null) {
  return status === "queued" || status === "converting" || status === "projecting";
}

function libraryStatusTone(status: string) {
  if (status === "ready" || status === "succeeded") return "ok";
  if (
    status === "queued" ||
    status === "uploading" ||
    status === "converting" ||
    status === "projecting" ||
    status === "ready_partial"
  ) {
    return "warn";
  }
  if (status === "failed" || status === "timed_out") return "danger";
  if (status === "cancelled") return "muted";
  return "info";
}

function findLibraryFormatCapability(
  item: Pick<LibraryItemDetail, "format_hint" | "uri">,
  capabilities: LibraryCapabilities,
) {
  const byId = capabilities.formats.find(
    (format) => format.format_id.toLowerCase() === item.format_hint.toLowerCase(),
  );
  if (byId) return byId;
  return matchingLibraryFormat(
    { name: item.uri, type: item.format_hint },
    capabilities,
  );
}

function validateLibraryUploadFile(
  file: File,
  capabilities: LibraryCapabilities,
  t: TFunction,
) {
  const format = matchingLibraryFormat(file, capabilities);
  if (!format) {
    return t("upload.errors.unsupportedFormat", {
      defaultValue: "This file format is not enabled for this workspace.",
    });
  }
  if (Number.isFinite(format.max_bytes) && file.size > format.max_bytes) {
    return t("upload.errors.tooLarge", {
      maxSize: formatBytes(format.max_bytes),
      defaultValue: "This file exceeds the {{maxSize}} limit for its format.",
    });
  }
  return null;
}

function formatBytes(bytes: number) {
  if (bytes < 1_000_000) return `${Math.max(1, Math.round(bytes / 1_000))} KB`;
  return `${Math.max(1, Math.round(bytes / 1_000_000))} MB`;
}

function libraryDetailAtArtifactVersion(
  detail: LibraryItemDetail,
  version: LibraryItemVersionPayload,
  artifact: LibraryArtifactPayload | null,
): LibraryItemDetail {
  return {
    ...detail,
    current_version: version,
    current_version_id: version.id,
    current_ready_version: null,
    current_ready_version_id: null,
    current_preview_version_id: version.id,
    versions: [...detail.versions.filter((item) => item.id !== version.id), version],
    artifacts: artifact
      ? [...detail.artifacts.filter((item) => item.id !== artifact.id), artifact]
      : detail.artifacts,
  };
}

function selectableMoveTargets(
  nodes: TreeNodePayload[],
  movingNode: TreeNodePayload,
) {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const isDescendant = (candidateId: string) => {
    let parentId = byId.get(candidateId)?.parent_id ?? null;
    while (parentId) {
      if (parentId === movingNode.id) {
        return true;
      }
      parentId = byId.get(parentId)?.parent_id ?? null;
    }
    return false;
  };
  return nodes.filter(
    (node) =>
      node.can_have_children &&
      node.id !== movingNode.id &&
      node.section === movingNode.section &&
      !isDescendant(node.id),
  );
}

function libraryExplorerTreeNodes(nodes: TreeNodePayload[]) {
  const visibleNodes = nodes.filter(
    (node) => node.target_kind !== "library_artifact",
  );
  const visibleNodeIds = new Set(visibleNodes.map((node) => node.id));
  const visibleChildrenByParentId = new Map<string, number>();
  for (const node of visibleNodes) {
    if (!node.parent_id || !visibleNodeIds.has(node.parent_id)) {
      continue;
    }
    visibleChildrenByParentId.set(
      node.parent_id,
      (visibleChildrenByParentId.get(node.parent_id) ?? 0) + 1,
    );
  }
  return visibleNodes.map((node) => {
    const childrenCount = visibleChildrenByParentId.get(node.id) ?? 0;
    return {
      ...node,
      can_have_children:
        node.node_kind === "folder"
          ? node.can_have_children
          : childrenCount > 0,
      children_count: childrenCount,
      // Recompute has_children against the FILTERED tree: the backend value
      // counts hidden library_artifact children, so a leaf whose only children
      // are artifacts kept a stale expand caret that opened to nothing (item 21).
      has_children: childrenCount > 0,
    };
  });
}
