import {
  Copy,
  ArrowRight,
  Edit,
  FileText,
  Folder,
  GitBranch,
  Globe,
  MoreHorizontal,
  Plus,
  RotateCcw,
  Share2,
  Trash2,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ComponentProps,
  type Dispatch,
  type SetStateAction,
} from "react";
import { useTranslation } from "react-i18next";
import {
  Link,
  useLocation,
  useNavigate,
  useSearchParams,
} from "react-router-dom";

import { GraphView } from "../graph/GraphView";
import { useWorkspaceGraphCapability } from "../graph/useWorkspaceGraphCapability";
import { useLabsPreferences } from "../../shared/hooks/useLabsPreferences";
import { MarkdownView } from "../pages/MarkdownView";
import { PageDescription, PageProperties } from "../pages/PageHeaderDetails";
import { PagePublicShareControl } from "../pages/PagePublicShareControl";
import { ContextVersionBar, DiscardDraftDialog, type ContextPageChange } from "./ContextVersionBar";
import { citationKeyForSource } from "../pages/editorCompletions";
import {
  contextGraphQuery,
  queryGraph,
  type GraphDepth,
  type GraphRelationScope,
  type GraphHistoryMode,
  type GraphNode,
  type GraphQueryPayload,
} from "../../shared/api/graph";
import {
  contextMediaPageVersionContentUrl,
  type ContextMediaAssetUrlResolver,
} from "../../shared/api/contextMedia";
import { apiErrorMessage } from "../../shared/api/client";
import type { LibraryItemTombstone } from "../../shared/api/library";
import {
  diffPageVersions,
  discardPageEdit,
  restorePageVersion,
} from "../../shared/api/pages";
import {
  readContextPageInspector,
  type ContextPageInspector,
} from "../../shared/api/context";
import {
  favoriteTargetKind,
  getTreeFavoriteSnapshot,
  subscribeTreeFavorites,
  toggleTreeFavorite,
  treeFavoriteKey,
  type TreeFavoriteScope,
} from "../../shared/api/treeFavorites";
import {
  getContextPageNeighbors,
  listContextPageActivity,
} from "../../shared/api/operations";
import type {
  ActivityItem,
  GraphNeighborEntry,
  GraphNeighborsPayload,
} from "../../shared/api/operations";
import type {
  ContextChangeHistory,
  ContextPageDetail,
  ContextPageSummary,
  VersionEntry,
} from "../../shared/api/context";
import { fetchTreeNodeIndexPreview, type TreeNodePayload } from "../../shared/api/workspace";
import { FolderSummaryCard } from "../../shared/components/FolderSummaryCard";
import { TreeIndexPreview } from "../../shared/components/TreeIndexPreview";
import { AvatarWithTimestamp } from "../../shared/components/Avatar";
import { Breadcrumbs } from "../../shared/components/Breadcrumbs";
import {
  ContentBacklinksPanel,
  ContentPropertiesPanel,
  ContentSummaryPanel,
} from "../../shared/components/ContentInspectorPanels";
import { CountChip } from "../../shared/components/CountChip";
import {
  HistoryActionButton,
  HistoryCard,
  HistoryChangesButton,
  HistoryChangesUnavailable,
  HistoryLineDelta,
} from "../../shared/components/HistoryCard";
import { HistoryDiffDialog } from "../../shared/components/HistoryDiffDialog";
import { HistoryGraphList } from "../../shared/components/HistoryGraphList";
import { Dialog } from "../../shared/components/Dialog";
import { WorkspaceFirstUseChecklist } from "../../shared/components/FirstUseChecklist";
import { NewItemDialog } from "../../shared/components/NewItemDialog";
import { ReaderTabs } from "../../shared/components/ReaderTabs";
import { RecentItemsList } from "../../shared/components/RecentItemsList";
import { RouteLoading } from "../../shared/components/RouteLoading";
import { StatusBanner } from "../../shared/components/StatusBanner";
import { StatusPill } from "../../shared/components/StatusPill";
import { TabbedInspector } from "../../shared/components/TabbedInspector";
import { TreeNodeContextMenu } from "../../shared/components/TreeNodeContextMenu";
import type { TreeNodeContextMenuAction } from "../../shared/components/TreeNodeContextMenu";
import {
  TreeSectionDialogs,
  TreeSectionRail,
  TreeSectionRetry,
  TreeSectionRouteContent,
} from "../../shared/components/TreeSection";
import type { Origin, RunTargetWrite, SettlementReads } from "../../shared/components/useTreeScreenResources";
import { WorkspaceLayout } from "../../shared/components/WorkspaceLayout";
import { targetBreadcrumbs } from "../../shared/components/treeBreadcrumbs";
import { isSemanticSectionRoot } from "../../shared/components/treeSectionRoot";
import { readContextPublishNotice } from "../../shared/lib/contextPublishNavigation";
import {
  contextNewHref,
  contextEditHref,
  contextPageHref,
  useRouteWorkspaceId,
  useWorkspaceRoute,
  workspacePath,
} from "../../shared/lib/workspaceRoutes";
import { TREE_VERSION_PARAM } from "../../shared/components/treeRouteState";
import { useAsyncLoad } from "../../shared/hooks/useAsyncLoad";
import { useDocumentTitle } from "../../shared/hooks/useDocumentTitle";
import { formatVersionTimestamp } from "../../shared/lib/datetime";
import {
  copyTextWithReason,
  type CopyTextDetailedResult,
} from "../../shared/lib/copyText";
import { ActivityEventCard } from "../../shared/components/ActivityEventCard";
import {
  contextHistoryNodes,
  contextHistoryPillTone,
  contextHistoryPresentation,
  isContextCommit,
  priorRelationForVersion,
} from "../../shared/lib/contextHistory";
import {
  buildHistoryGraph,
  type HistoryGraphRow,
} from "../../shared/lib/historyGraph";
import { normalizeVersionPair } from "../../shared/lib/historyVersionPair";
import { useVersionPairDiff } from "../../shared/hooks/useVersionPairDiff";
import { domainLabel, humanizeEnum, pageTypeLabel } from "../../shared/lib/domainLabel";
import { searchResultHref } from "../../shared/lib/searchResultHref";
import { isEditorRole } from "../../shared/workspace/permissions";
import { useOptionalAuth } from "../../shared/auth/AuthContext";
import { useOptionalWorkspaceContext } from "../../shared/workspace/WorkspaceContext";

import {
  CONTEXT_CHILD_TAB_PAGE_PARAM,
  CONTEXT_FOLDER_CHILD_PAGE_PARAM,
  EMPTY_BASELINE_COMPARE_PARAM,
  contextVersionSearch,
  mergeByKey,
  useContextScreenResources,
  type ContextDraftFilter,
} from "./useContextScreenResources";

const CONTEXT_CHILD_PAGE_SIZE = 5;
const NO_TOMBSTONES: LibraryItemTombstone[] = [];
type ContextGraphSession = {
  pageScope: string;
  versionId: string | null;
  query: GraphQueryPayload["query"];
  scene: { graph: GraphQueryPayload; staticGraph: GraphQueryPayload } | null;
};
type PublishedVersionInfo = {
  version_id: string;
  version_no: number;
  published_at: string;
};

type ContextDetailWithPublishedVersion = ContextPageDetail & {
  published_version_info?: PublishedVersionInfo | null;
};

export function ContextScreen() {
  const actorId = useOptionalAuth()?.user?.user_id ?? null;
  const workspaceContext = useOptionalWorkspaceContext();
  const selectedId = useRouteWorkspaceId();
  const selectedWorkspace = workspaceContext?.selectedWorkspace?.id === selectedId
    ? workspaceContext.selectedWorkspace
    : workspaceContext?.workspaces?.find((workspace) => workspace.id === selectedId);
  const observedRole = selectedWorkspace?.role ?? null;
  // This is the owner of the whole Context payload and Reader, not just its
  // canvas. Replace it in this render so previous-authority content and pins
  // disappear before fresh reads; unmount cleanup also fences late requests.
  const authorityKey = JSON.stringify([actorId, selectedId, observedRole]);
  return <ScopedContextScreen key={authorityKey} />;
}

function ScopedContextScreen() {
  const { t } = useTranslation("context");
  // Codex #25: hide write affordances from viewers (the backend re-enforces).
  const auth = useOptionalAuth();
  const workspaceContext = useOptionalWorkspaceContext();
  const workspaceRoute = useWorkspaceRoute();
  const routeWorkspaceId = useRouteWorkspaceId();
  const routeWorkspace = workspaceContext?.selectedWorkspace?.id === routeWorkspaceId
    ? workspaceContext.selectedWorkspace
    : (workspaceContext?.workspaces ?? []).find(
        (workspace) => workspace.id === routeWorkspaceId,
      ) ?? null;
  const canEdit = isEditorRole(routeWorkspace?.role);
  const [treeCopyFeedback, setTreeCopyFeedback] =
    useState<CopyTextDetailedResult | null>(null);
  useEffect(() => {
    if (!treeCopyFeedback) {
      return undefined;
    }
    const timer = window.setTimeout(
      () => setTreeCopyFeedback(null),
      treeCopyFeedback.status === "copied" ? 1800 : 5000,
    );
    return () => window.clearTimeout(timer);
  }, [treeCopyFeedback]);
  const [draftFilter, setDraftFilter] = useState<ContextDraftFilter>("all");
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedReadVersionId = searchParams.get(TREE_VERSION_PARAM);
  const routedPageId = workspaceRoute?.targetKind === "page"
    ? workspaceRoute.targetId
    : null;
  const workspaceId = routeWorkspaceId;
  const pageScope = JSON.stringify([workspaceId, auth?.user?.user_id, routeWorkspace?.role, routedPageId]);
  const [publishArrival] = useState(() => {
    const notice = readContextPublishNotice(location.state);
    return notice && { notice, scope: pageScope, path: `${location.pathname}${location.search}` };
  });
  const contextPublishNotice = publishArrival?.scope === pageScope && selectedReadVersionId === null
    ? publishArrival.notice : null;
  const routedFolderId = workspaceRoute?.targetKind === "folder" ? workspaceRoute.targetId : null;
  const folderCreateRoute = Boolean(
    workspaceRoute?.create && workspaceRoute.section === "context" && workspaceRoute.targetKind === "folder",
  );
  const routeFolderParentId = searchParams.get("parent");
  useEffect(() => {
    if (publishArrival && publishArrival.path === `${location.pathname}${location.search}` &&
      readContextPublishNotice(location.state)) {
      void navigate(publishArrival.path, { replace: true, state: null });
    }
  }, [publishArrival, location.pathname, location.search, location.state, navigate]);

  const {
    records, nodes, breadcrumbNodes, activeFolder, activeNodeId, target, createParentId,
    rail, dialogs, routeContent, createFolder, folderParent, eligibleParentNodes, saveNavSummary, selectNode, selectTarget: selectPage,
    append, loadMore, read, captureOrigin, confirmedChange, targetChange, runTargetWrite, settling,
    copyNodeLink, history: historyPages,
  } = useContextScreenResources({
    workspaceId,
    actorId: auth?.user?.user_id ?? null,
    role: routeWorkspace?.role ?? null,
    canEdit,
    visitKey: location.key,
    route: routedPageId ? { kind: "page", id: routedPageId, versionId: selectedReadVersionId }
      : routedFolderId ? { kind: "folder", id: routedFolderId }
        : folderCreateRoute ? { kind: "create", parentId: routeFolderParentId } : { kind: "home" },
    search: searchParams,
    draftFilter,
    onCopyNodeLinkResult: setTreeCopyFeedback,
    treeEditMessages: {
      dropReason: "Drag-and-drop move in Context explorer",
      failureMessages: { move: t("errors.moveTreeNode"), reorder: t("errors.reorderTreeNode") },
      folderParentUnavailable: t("errors.folderParentUnavailable"),
    },
  });

  const displayedDetail = target?.view ?? null;
  const [graphSession, setGraphSession] = useState<ContextGraphSession | null>(null);
  // A pinned route can return to the default reader after a write. Keep
  // the Graph session through that read until the displayed version is known.
  if (graphSession && (graphSession.pageScope !== pageScope ||
    (displayedDetail && graphSession.versionId !== (displayedDetail.version_info?.version_id ?? null)))) {
    setGraphSession(null);
  }
  const selectedNode = activeFolder ?? nodes.find((node) => node.id === activeNodeId) ?? null;
  const overviewItems = records.list.value?.rows ?? [];
  const overviewTotal = records.list.value?.total ?? null;
  const overviewHasMore = records.list.value?.hasMore ?? false;
  const loadingMore = append.pending || records.list.status === "pending";
  const favoriteScope = rail.favoriteScope;
  const history = records.history;
  const contextPolicy = records.tree.value?.policies.context;
  const contextRoot = nodes.find((node) => isSemanticSectionRoot(node, t("rail.title"))) ?? null;
  const { node: routeFolderParent, valid: routeFolderParentValid } = folderParent(routeFolderParentId);
  const invalidFolderCreate = folderCreateRoute && (
    !canEdit || (records.tree.value !== null && !routeFolderParentValid)
  );
  const activeNewItemDialog = canEdit && folderCreateRoute && routeFolderParentValid &&
    records.tree.value !== null;

  const draftStateLabel = t("filters.draftState", {
    defaultValue: "Draft state",
  });
  const draftFilterControl = canEdit ? (
    <div className="context-list-filters">
      <span className="eyebrow">{draftStateLabel}</span>
      <label className="select-field compact">
        <select
          aria-label={draftStateLabel}
          value={draftFilter}
          onChange={(event) =>
            setDraftFilter(event.target.value as ContextDraftFilter)
          }
        >
          <option value="all">
            {t("filters.draftOptions.all", {
              defaultValue: "All pages",
            })}
          </option>
          <option value="with">
            {t("filters.draftOptions.with", {
              defaultValue: "Has unpublished draft",
            })}
          </option>
          <option value="without">
            {t("filters.draftOptions.without", {
              defaultValue: "No unpublished draft",
            })}
          </option>
        </select>
      </label>
    </div>
  ) : null;

  function createPage(input: { parentNodeId: string | null; title: string }) {
    const href = contextNewHref(workspaceId, input.parentNodeId);
    const titleQuery = input.title.trim()
      ? `${href.includes("?") ? "&" : "?"}title=${encodeURIComponent(input.title.trim())}`
      : "";
    navigate(`${href}${titleQuery}`);
  }

  const folderChildMeta = (child: TreeNodePayload) => {
    const listedPage = child.target_id
      ? overviewItems.find((candidate) => candidate.id === child.target_id)
      : null;
    const pageType = child.target_meta?.page_type ?? listedPage?.page_type;
    const lifecycleStatus =
      child.target_meta?.lifecycle_status ?? listedPage?.lifecycle_status;
    return {
      subtitle: pageType
        ? `${pageTypeLabel(pageType)} · ${lifecycleStatus ?? ""}`
        : "",
      pillStatus: child.target_kind ?? child.node_kind,
      pillLabel: domainLabel(
        "context",
        "nodeKind",
        child.target_kind ?? child.node_kind,
      ),
    };
  };

  const displayedSelection = useRef({ scope: pageScope, versionId: selectedReadVersionId });
  useLayoutEffect(() => {
    displayedSelection.current = { scope: pageScope, versionId: selectedReadVersionId };
  }, [pageScope, selectedReadVersionId]);

  // Write handlers retain this callback for the page and version they started from.
  const refreshDisplayedVersion = useCallback((origin: Origin) => {
    const { scope, versionId } = displayedSelection.current;
    if (origin.sameScope() && scope === pageScope && versionId === selectedReadVersionId) {
      void read(["history", "detail"]);
    }
  }, [read, pageScope, selectedReadVersionId]);

  const [writeNotice, setWriteNotice] = useState<{ scope: string; versionId: string | null; message: string } | null>(null);
  if (writeNotice && writeNotice.scope !== pageScope) setWriteNotice(null);

  const confirmPageChange: ContextPageChange = (origin, destination, notice) => {
    if (!routedPageId || !origin.sameScope()) return;
    const sameVisit = origin.sameVisit();
    const destinationVersionId = !sameVisit || destination === "current" ? selectedReadVersionId : null;
    const reads = confirmedChange(origin, targetChange(routedPageId, destinationVersionId === selectedReadVersionId));
    const selection = displayedSelection.current;
    if (notice && selection.scope === pageScope && (sameVisit || selection.versionId === selectedReadVersionId)) {
      setWriteNotice({ scope: pageScope, versionId: destinationVersionId, message: notice });
    }
    if (!sameVisit || destination === "current") return reads;
    if (destination === "view") {
      setSearchParams(contextVersionSearch(searchParams, null));
      return reads;
    }
    const nextParams = new URLSearchParams(searchParams);
    nextParams.delete(CONTEXT_FOLDER_CHILD_PAGE_PARAM);
    nextParams.delete(CONTEXT_CHILD_TAB_PAGE_PARAM);
    nextParams.delete(TREE_VERSION_PARAM);
    if (destination === "restore") {
      nextParams.delete("compareFrom");
      nextParams.delete("compareTo");
    }
    if (nextParams.toString() !== searchParams.toString()) {
      const query = nextParams.toString();
      navigate(contextPageHref(workspaceId, routedPageId) + (query ? `?${query}` : ""), { replace: true });
    }
    return reads;
  };

  function confirmPublicChange(origin: Origin) {
    if (!routedPageId) return;
    return confirmedChange(origin, {
      ...targetChange(routedPageId),
      target: { id: routedPageId, invalidate: ["detail"] },
    });
  }

  useDocumentTitle(displayedDetail?.title ?? null, " - ");

  const newPageAction = canEdit ? (
    <Link className="icon-button primary" to={contextNewHref(workspaceId, createParentId)}>
      <Plus size={16} aria-hidden="true" />
      <span>{t("header.newPage", { defaultValue: "New Context page" })}</span>
    </Link>
  ) : null;
  return (
    <>
      <WorkspaceLayout
        defaultInspectorOpen={false}
        lazyInspector
        inspectorLabel={t("layout.details", { defaultValue: "Details" })}
        layoutKey="context"
        leftLabel={t("layout.explorer", { defaultValue: "Explorer" })}
        mobileAction={newPageAction}
        variant="context"
        left={({
          expandWidthLabel,
          expandWidthAtMax,
          onClose,
          onExpandWidth,
        }) => (
          <TreeSectionRail
            rail={rail}
            title={t("rail.title")}
            emptyLabel={t("rail.empty")}
            treeRefreshError={t("errors.refreshTree")}
            expandWidthLabel={expandWidthLabel}
            expandWidthAtMax={expandWidthAtMax}
            creation={{
              page: createPage,
              folder: contextPolicy?.allow_user_folder_create === true ? createFolder : undefined,
            }}
            onClose={onClose}
            onExpandWidth={onExpandWidth}
          />
        )}
        main={
          <section className="feature-main feature-main--reader context-main">
            <Breadcrumbs
              items={targetBreadcrumbs({
                basePath: workspacePath(workspaceId, "context"),
                workspaceId,
                rootLabel: t("breadcrumb.root", { defaultValue: "Context" }),
                nodes: breadcrumbNodes,
                targetId: displayedDetail?.id,
                targetNodeId: activeNodeId,
                fallbackLabel: displayedDetail?.title,
              })}
            />
            {!routedPageId && (!routedFolderId || activeFolder) && !invalidFolderCreate ? (
              <div className="feature-header">
                <div>
                  <p className="eyebrow">
                    {t("header.eyebrow", { defaultValue: "Knowledge base" })}
                  </p>
                  <h1>{t("header.title", { defaultValue: "Context" })}</h1>
                  <p className="feature-subtitle">
                    {t("header.subtitle", {
                      defaultValue:
                        "Published pages are the default for people and AI. Editors can also read open drafts.",
                    })}
                  </p>
                </div>
                {newPageAction ? (
                  <div className="feature-header-actions context-create-desktop">
                    {newPageAction}
                  </div>
                ) : null}
              </div>
            ) : null}
            {contextPublishNotice ? (
              <StatusBanner
                tone={
                  contextPublishNotice.kind === "review_failed" ? "warning" : "info"
                }
              >
                {t(`publishArrival.${contextPublishNotice.kind}`, {
                  defaultValue: "Published.",
                  error:
                    contextPublishNotice.kind === "review_failed"
                      ? contextPublishNotice.error
                      : undefined,
                })}
              </StatusBanner>
            ) : null}
            {writeNotice?.scope === pageScope && writeNotice.versionId === selectedReadVersionId ? (
              <StatusBanner tone="info">{writeNotice.message}</StatusBanner>
            ) : null}
            {treeCopyFeedback ? (
              <StatusBanner
                tone={
                  treeCopyFeedback.status === "unavailable" ? "warning" : "info"
                }
              >
                {treeCopyFeedback.status === "copied"
                  ? t("actions.linkCopied")
                  : treeCopyFeedback.status === "selected"
                    ? t("actions.linkSelected")
                    : t(
                        `actions.linkCopyReasons.${treeCopyFeedback.reason ?? "selection"}`,
                      )}
              </StatusBanner>
            ) : null}
            <TreeSectionRouteContent
              route={{ ...routeContent, notFound: routeContent.notFound || invalidFolderCreate }}
              messages={{
                loadingTarget: t("loading"),
                loadError: t("errors.loadDetail"),
                unavailable: t("errors.itemUnavailable"),
                selectionUnavailable: t("errors.versionUnavailable"),
              }}
            >
              {displayedDetail ? (
                <ContextReader
                  key={`${workspaceId}:${displayedDetail.id}:${displayedDetail.version_info?.version_id ?? ""}`}
                  canEdit={canEdit}
                  detail={displayedDetail}
                  detailRevision={records.detail.revision}
                  graphPageScope={pageScope}
                  graphSession={graphSession}
                  setGraphSession={setGraphSession}
                  favoriteScope={favoriteScope}
                  loadedHistory={historyPages.loaded}
                  loadOlderHistory={historyPages.loadOlder}
                  historyLoadingOlder={historyPages.loadingOlder}
                  historyOlderFailed={historyPages.olderFailed}
                  historyLoading={history.status === "pending" && !history.value}
                  historyError={history.status === "error" && !historyPages.olderFailed
                    ? apiErrorMessage(history.error, t("history.loadFailed")) : null}
                  onHistoryRetry={() => read(["history"])}
                  node={selectedNode}
                  nodes={nodes}
                  treeReady={records.tree.status === "ready"}
                  tombstones={records.tombstones.value ?? NO_TOMBSTONES}
                  workspaceId={workspaceId || null}
                  onCopyNodeLink={copyNodeLink}
                  onDeleteNode={rail.onDeleteNode}
                  onMoveNode={rail.onMoveNode}
                  onRenameNode={rail.onRenameNode}
                  onSelectNode={selectNode}
                  captureOrigin={captureOrigin}
                  onVersionRefresh={refreshDisplayedVersion}
                  settling={settling}
                  runTargetWrite={runTargetWrite}
                  onPageChanged={confirmPageChange}
                  onPublicChange={confirmPublicChange}
                />
              ) : activeFolder ? (
                <ContextFolderSummaryCard
                  canEdit={canEdit}
                  childMeta={folderChildMeta}
                  childrenLoaded={records.tree.value !== null}
                  eyebrow={domainLabel(
                    "context",
                    "nodeKind",
                    activeFolder.node_kind,
                  )}
                  fallbackSummary={activeFolder.nav_summary_auto ?? null}
                  loadIndexPreview={
                    activeFolder.node_kind === "folder"
                      ? () =>
                          fetchTreeNodeIndexPreview(
                            workspaceId,
                            activeFolder.id,
                          )
                      : undefined
                  }
                  node={activeFolder}
                  nodes={breadcrumbNodes}
                  onSaveNavSummary={(navSummary) =>
                    saveNavSummary(activeFolder, navSummary)
                  }
                  onSelectNode={selectNode}
                  workspaceId={workspaceId}
                />
              ) : (
                <>
                  {records.list.status === "error" ? (
                    <TreeSectionRetry message={apiErrorMessage(records.list.error, t("errors.load"))} onRetry={() => read(["list"])} />
                  ) : null}
                  {append.error ? (
                    <TreeSectionRetry message={apiErrorMessage(append.error, t("errors.load"))} onRetry={loadMore} />
                  ) : null}
                  {contextRoot ? (
                    <ContextFolderSummaryCard
                      canEdit={false}
                      childMeta={folderChildMeta}
                      childrenLoaded={records.tree.value !== null}
                      eyebrow={t("home.eyebrow", { defaultValue: "Context home" })}
                      fallbackSummary={contextRoot.nav_summary_auto ?? null}
                      loadIndexPreview={() =>
                        fetchTreeNodeIndexPreview(workspaceId, contextRoot.id)
                      }
                      node={contextRoot}
                      nodes={nodes}
                      onSelectNode={selectNode}
                      workspaceId={workspaceId}
                    />
                  ) : null}
                  <RecentItemsList
                    kind="context"
                    items={overviewItems}
                    total={overviewTotal}
                    hasMore={overviewHasMore}
                    loading={loadingMore}
                    onLoadMore={loadMore}
                    onSelect={selectPage}
                    activeId={null}
                    headingLabel={t("panel.recentHeading", {
                      defaultValue: "Recent updates",
                    })}
                    emptyHeading={!records.list.value ? (
                      records.list.status === "pending" ? <RouteLoading label={t("loading")} /> : null
                    ) : !contextRoot ? (
                      <ContextPageList activeId={null} onSelect={selectPage} pages={[]} workspaceId={routeWorkspaceId} />
                    ) : t("empty.title", { defaultValue: "No Context pages yet" })}
                    loadMoreLabel={t("list.loadMore", {
                      defaultValue: "Load more",
                    })}
                    loadingMoreLabel={t("list.loadingMore", {
                      defaultValue: "Loading…",
                    })}
                    noun={t(
                      (overviewTotal ?? overviewItems.length) === 1
                        ? "units.item_one"
                        : "units.item_other",
                      {
                        defaultValue:
                          (overviewTotal ?? overviewItems.length) === 1
                            ? "item"
                            : "items",
                      },
                    )}
                    headerAction={draftFilterControl}
                    renderRow={(page, isActive) => {
                      if (contextRoot) return <ContextHomeRecentRow page={page} onSelect={selectPage} />;
                      // U-7: a never-published page is itself `lifecycle_status
                      // === "draft"`, so pairing it with "Unpublished draft" reads
                      // as two labels for one fact. Show the second badge only
                      // when the page's live state is something other than draft
                      // (i.e. it has been published at least once and now carries
                      // newer staged edits).
                      const showDraftBadge =
                        Boolean(page.latest_draft_version_id) &&
                        page.lifecycle_status !== "draft";
                      return (
                        <button
                          aria-pressed={isActive}
                          className={`entity-row selectable-row ${
                            isActive ? "active" : ""
                          }`}
                          key={page.id}
                          type="button"
                          onClick={() => selectPage(page.id)}
                        >
                          <FileText size={16} aria-hidden="true" />
                          <div>
                            <strong>{page.title}</strong>
                            <p>{page.slug}</p>
                          </div>
                          <span>
                            {pageTypeLabel(page.page_type)}
                          </span>
                          {/* U-1: keep the grid's child count fixed at 4 regardless
                          of how many badges apply (see .row-badges, shared
                          with SearchScreen's .operations-row rows). */}
                          <span className="row-badges">
                            <StatusPill status={page.lifecycle_status} compact />
                            {showDraftBadge ? (
                              <StatusPill
                                status="draft"
                                compact
                                label={t("list.draftIndicator", {
                                  defaultValue: "Unpublished draft",
                                })}
                              />
                            ) : null}
                          </span>
                        </button>
                      );
                    }}
                  />
                </>
              )}
            </TreeSectionRouteContent>
          </section>
        }
        inspector={
          target ? (
            <ContextInspector
              key={`${workspaceId}:${target.detail.id}:${target.detail.version_info?.version_id ?? ""}`}
              detail={target.detail}
              revision={records.detail.revision}
              workspaceId={workspaceId}
            />
          ) : undefined
        }
      />
      {activeNewItemDialog ? (
        <NewItemDialog
          key={`${location.pathname}?${searchParams.toString()}`}
          canCreateFolder={contextPolicy?.allow_user_folder_create === true}
          canCreatePage
          initialItemType="folder"
          initialParentId={routeFolderParentId ?? ""}
          parentLabel={
            routeFolderParent?.title ?? t("rail.title", { defaultValue: "Context" })
          }
          parentNodes={eligibleParentNodes}
          rootLabel={t("rail.title", { defaultValue: "Context" })}
          onClose={(reason) => {
            if (reason === "cancel" && folderCreateRoute) {
              void navigate(workspacePath(workspaceId, "context"), { replace: true });
            }
          }}
          onSubmit={(input) => {
            if (input.itemType === "page") {
              createPage({
                parentNodeId: input.parentNodeId,
                title: input.title,
              });
              return;
            }
            return createFolder({
              parentNodeId: input.parentNodeId,
              slug: input.slug,
              title: input.title,
            });
          }}
        />
      ) : null}
      <TreeSectionDialogs dialogs={dialogs} />
    </>
  );
}

function ContextPageList({
  pages,
  activeId,
  onSelect,
  workspaceId,
}: {
  pages: ContextPageSummary[];
  activeId: string | null;
  onSelect: (pageId: string) => void;
  workspaceId: string;
}) {
  const { t } = useTranslation("context");
  if (pages.length === 0) {
    return (
      <div className="empty-state empty-state-rich">
        <FileText size={22} aria-hidden="true" />
        <h2>{t("empty.title", { defaultValue: "No Context pages yet" })}</h2>
        <p>
          {t("empty.description", {
            defaultValue:
              "Context pages are durable knowledge that Ask and Agent workflows can cite.",
          })}
        </p>
        <WorkspaceFirstUseChecklist nextStep="context" />
        <div className="empty-state-actions">
          <Link className="icon-button primary" to={contextNewHref(workspaceId)}>
            {t("empty.writeFirst", {
              defaultValue: "Write first Context page",
            })}
          </Link>
          <Link className="icon-button text-button" to={workspacePath(workspaceId, "library")}>
            {t("empty.openLibrary", { defaultValue: "Open Library" })}
          </Link>
        </div>
      </div>
    );
  }
  const countLabel = t(
    pages.length === 1 ? "units.page_one" : "units.page_other",
    { defaultValue: pages.length === 1 ? "page" : "pages" },
  );
  return (
    <section className="feature-section">
      <div className="panel-header">
        <div className="panel-title-with-count">
          <span>{t("header.title", { defaultValue: "Context" })}</span>
          <CountChip compact label={countLabel} value={pages.length} />
        </div>
      </div>
      <div className="entity-list">
        {pages.map((page) => (
          <button
            aria-pressed={page.id === activeId}
            className={`entity-row selectable-row ${
              page.id === activeId ? "active" : ""
            }`}
            key={page.id}
            type="button"
            onClick={() => onSelect(page.id)}
          >
            <FileText size={16} aria-hidden="true" />
            <div>
              <strong>{page.title}</strong>
              <p>{page.slug}</p>
            </div>
            <span>{pageTypeLabel(page.page_type)}</span>
            <StatusPill status={page.lifecycle_status} compact />
            {page.latest_draft_version_id ? (
              <StatusPill
                status="draft"
                compact
                label={t("list.draftIndicator", {
                  defaultValue: "Unpublished draft",
                })}
              />
            ) : null}
          </button>
        ))}
      </div>
    </section>
  );
}

type ContextReaderTab = "view" | "history" | "graph" | "activity" | "children";
type CompareOrigin = "banner" | "history" | "deep-link";
type ComparePair = {
  from: string | null;
  to: string;
  origin: CompareOrigin;
};

// URL stand-in for `from: null` (the v0 empty baseline). Dropping the param
// instead would make the deep link unrestorable: the restore effect cannot
// tell "compare v1 against nothing" from a half-built URL.

type CompareCandidate = ComparePair;

function contextReaderTabFromParam(value: string | null): ContextReaderTab {
  return value === "history" || value === "graph" || value === "activity" || value === "children"
    ? value
    : "view";
}

function normalizeComparePair(
  versions: VersionEntry[],
  candidate: CompareCandidate,
): ComparePair | null {
  return normalizeVersionPair(contextHistoryNodes(versions), candidate);
}

function comparePairCrossesLineage(
  versions: VersionEntry[],
  pair: ComparePair | null,
): boolean {
  if (!pair?.from) {
    return false;
  }
  const byId = new Map(versions.map((entry) => [entry.version_id, entry]));
  let cursor = byId.get(pair.to);
  const visited = new Set<string>();
  while (cursor && !visited.has(cursor.version_id)) {
    visited.add(cursor.version_id);
    const priorId = cursor.prior_version_id;
    if (priorId === pair.from) {
      return false;
    }
    if (priorId === null) {
      return true;
    }
    if (typeof priorId !== "string") {
      return false;
    }
    cursor = byId.get(priorId);
    if (!cursor) {
      // The visible history may omit an ancestor. Without its metadata the
      // frontend cannot honestly classify the pair as cross-lineage.
      return false;
    }
  }
  return false;
}

function ContextReader({
  canEdit,
  detail,
  detailRevision,
  graphPageScope,
  graphSession,
  setGraphSession,
  favoriteScope,
  loadedHistory,
  loadOlderHistory,
  historyLoadingOlder,
  historyOlderFailed,
  historyLoading,
  historyError,
  onHistoryRetry,
  node,
  nodes,
  treeReady,
  tombstones,
  workspaceId,
  onCopyNodeLink,
  onDeleteNode,
  onMoveNode,
  onRenameNode,
  onSelectNode,
  captureOrigin,
  onVersionRefresh,
  settling,
  runTargetWrite,
  onPageChanged,
  onPublicChange,
}: {
  canEdit: boolean;
  detail: ContextPageDetail;
  detailRevision: number;
  graphPageScope: string;
  graphSession: ContextGraphSession | null;
  setGraphSession: Dispatch<SetStateAction<ContextGraphSession | null>>;
  favoriteScope?: TreeFavoriteScope;
  loadedHistory: ContextChangeHistory | null;
  loadOlderHistory: (targetIds?: readonly string[]) => Promise<void>;
  historyLoadingOlder: boolean;
  historyOlderFailed: boolean;
  historyLoading: boolean;
  historyError: string | null;
  onHistoryRetry: () => void;
  node: TreeNodePayload | null;
  nodes: TreeNodePayload[];
  treeReady: boolean;
  tombstones: LibraryItemTombstone[];
  workspaceId: string | null;
  onCopyNodeLink: (node: TreeNodePayload) => Promise<CopyTextDetailedResult>;
  onDeleteNode?: (node: TreeNodePayload) => void;
  onMoveNode?: (node: TreeNodePayload) => void;
  onRenameNode?: (node: TreeNodePayload) => void;
  onSelectNode: (node: TreeNodePayload) => void;
  captureOrigin: () => Origin;
  onVersionRefresh: (origin: Origin) => void;
  settling: (targetId: string, versionId?: string) => boolean;
  runTargetWrite: RunTargetWrite;
  onPageChanged: ContextPageChange;
  onPublicChange: (origin: Origin) => SettlementReads;
}) {
  const { t } = useTranslation("context");
  const { t: tShell } = useTranslation("shell");
  const { preferences: labsPreferences } = useLabsPreferences();
  const workspaceGraph = useWorkspaceGraphCapability(labsPreferences.knowledgeMap ? workspaceId : null);
  const workspaceContext = useOptionalWorkspaceContext();
  const [searchParams, setSearchParams] = useSearchParams();
  const tabParam = searchParams.get("tab");
  const compareFromParam = searchParams.get("compareFrom");
  const compareToParam = searchParams.get("compareTo");
  const routeTab = contextReaderTabFromParam(tabParam);
  const combinedInto = detail.version_info?.combined_into_version_id;
  useEffect(() => {
    if (!canEdit || !combinedInto || routeTab === "history" || compareFromParam || compareToParam
      || searchParams.get(TREE_VERSION_PARAM) !== detail.version_info?.version_id) return;
    const next = new URLSearchParams(searchParams);
    next.set(TREE_VERSION_PARAM, combinedInto);
    setSearchParams(next, { replace: true });
  }, [canEdit, combinedInto, compareFromParam, compareToParam, detail.version_info?.version_id, routeTab, searchParams, setSearchParams]);
  const directChildren = useMemo(
    () => (node ? orderedContextChildren(nodes, node.id) : []),
    [node, nodes],
  );
  const hasChildren = directChildren.length > 0;
  const versions = useMemo(
    () => loadedHistory?.versions ?? [],
    [loadedHistory],
  );
  const historyLoadError = historyOlderFailed
    ? t("history.loadOlderFailed", { defaultValue: "Could not load older versions." })
    : null;
  // The URL is the tab source of truth. Keeping a second local tab state made
  // BrowserRouter popstate navigation restore the search string while the UI
  // remained on the previously clicked tab until another render happened.
  const tab: ContextReaderTab =
    routeTab === "children" && !hasChildren ? "view" : routeTab;
  const graphRequested = tab === "graph" || graphSession !== null;
  // Reader identity is scoped to workspace, page, and visible head above. A
  // scene is loaded only on first activation and stays mounted across tabs;
  // neither its latency nor failure participates in body/Inspector loading.
  const graph = graphSession?.scene?.graph ?? null;
  const staticGraph = graphSession?.scene?.staticGraph ?? null;
  const [graphFailed, setGraphFailed] = useState(false);
  const graphQueryRef = useRef<GraphQueryPayload["query"] | null>(graphSession?.query ?? null);
  const currentGraphDepthRef = useRef<GraphDepth>(1);
  const currentGraphScopeRef = useRef<GraphRelationScope>("direct");
  useEffect(() => {
    currentGraphDepthRef.current = 1;
    currentGraphScopeRef.current = "direct";
  }, [detail.id, workspaceId]);
  useEffect(() => {
    if (graph?.history.mode === "current") {
      currentGraphDepthRef.current = graph.query.depth === 1 ? 1 : 2;
      currentGraphScopeRef.current = graph.query.relation_scope ?? "neighbors";
    }
  }, [graph]);
  const graphRequestRef = useRef<{
    controller: AbortController | null;
    generation: number;
    pageId: string | null;
  }>({
    controller: null,
    generation: 0,
    pageId: detail.id,
  });
  const [comparePair, setComparePair] = useState<ComparePair | null>(null);
  const contextMediaVersionId = detail.version_info?.version_id ?? null;
  const resolveContextMediaAsset = useMemo<ContextMediaAssetUrlResolver>(
    () => (assetId: string) =>
      contextMediaVersionId && workspaceId
        ? {
            status: "ready",
            url: contextMediaPageVersionContentUrl(
              workspaceId,
              detail.id,
              contextMediaVersionId,
              assetId,
            ),
          }
        : { status: "unavailable", reason: "version_unavailable" },
    [contextMediaVersionId, detail.id, workspaceId],
  );
  const [compareStateError, setCompareStateError] = useState<string | null>(
    null,
  );
  const appliedCompareRouteRef = useRef<string | null>(null);
  const [activityItems, setActivityItems] = useState<ActivityItem[] | null>(
    null,
  );
  const [activityNextCursor, setActivityNextCursor] = useState<string | null>(
    null,
  );
  const [activityLoadingMore, setActivityLoadingMore] = useState(false);
  const activityLoadGenerationRef = useRef(0);
  const [activityError, setActivityError] = useState<string | null>(null);
  const [shareOpen, setShareOpen] = useState(false);
  const [historyFocusVersionId, setHistoryFocusVersionId] = useState<
    string | null
  >(null);
  const pendingHistoryFocusRef = useRef<{
    detailId: string;
    versionId: string;
  } | null>(null);
  const historyFocusRevisionRef = useRef(0);
  const isPublic = Boolean(detail.is_public);
  useEffect(() => {
    setComparePair(null);
    setCompareStateError(null);
    appliedCompareRouteRef.current = null;
    setShareOpen(false);
    setHistoryFocusVersionId(null);
    pendingHistoryFocusRef.current = null;
  }, [detail.id]);
  useEffect(() => {
    if (tab !== routeTab && treeReady) {
      const next = new URLSearchParams(searchParams);
      next.delete("tab");
      next.delete(CONTEXT_CHILD_TAB_PAGE_PARAM);
      setSearchParams(next, { replace: true });
    }
    if (routeTab !== "history") {
      setHistoryFocusVersionId(null);
      pendingHistoryFocusRef.current = null;
      setComparePair(null);
      setCompareStateError(null);
      appliedCompareRouteRef.current = null;
    }
  }, [detail.id, routeTab, searchParams, setSearchParams, tab, treeReady]);
  useEffect(() => {
    // Abort both the deferred initial request and subsequent graph actions when
    // this workspace/page/head-scoped Reader is replaced or unmounted.
    const previous = graphRequestRef.current;
    previous.controller?.abort();
    graphRequestRef.current = {
      controller: null,
      generation: previous.generation + 1,
      pageId: detail.id,
    };
    return () => {
      const current = graphRequestRef.current;
      if (current.pageId !== detail.id) {
        return;
      }
      current.controller?.abort();
      graphRequestRef.current = {
        controller: null,
        generation: current.generation + 1,
        pageId: current.pageId,
      };
    };
  }, [detail.id, workspaceId]);

  // A comparison is the route's compareFrom/compareTo. Every entry point --
  // a History row, the draft band, a pending review, a shared link -- only
  // sets them; the route effect below opens it.
  const openComparison = useCallback((candidate: CompareCandidate) => {
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous);
      next.set("tab", "history");
      next.set("compareFrom", candidate.from ?? EMPTY_BASELINE_COMPARE_PARAM);
      next.set("compareTo", candidate.to);
      return next;
    });
  }, [setSearchParams]);

  const openHistoryComparison = useCallback(
    async (entry: VersionEntry) => {
      const relation = priorRelationForVersion(entry);
      const parentId = entry.prior_version_id;
      if (relation !== "visible" || !parentId) {
        setComparePair(null);
        setCompareStateError(
          relation === "root"
            ? t("history.firstVersionNoComparison", {
                defaultValue:
                  "The first version has no previous version to compare.",
              })
            : t("history.previousVersionUnavailable", {
                defaultValue: "The previous version is not available.",
              }),
        );
        return;
      }

      openComparison({ from: parentId, to: entry.version_id, origin: "history" });
    },
    [openComparison, t],
  );

  // Opens the route's comparison. Older History pages load until both
  // versions are there; the pair is invalid only once every page is loaded
  // and a version is still missing. A failed load keeps the link (History
  // shows the error), and a route that moved on ignores what was loading.
  useEffect(() => {
    if (!compareFromParam || !compareToParam) {
      setComparePair(null);
      appliedCompareRouteRef.current = null;
      return;
    }
    const from = compareFromParam === EMPTY_BASELINE_COMPARE_PARAM ? null : compareFromParam;
    const routeKey = `${detail.id}:${from ?? ""}:${compareToParam}`;
    if (appliedCompareRouteRef.current === routeKey || !loadedHistory) {
      return;
    }
    const candidate: CompareCandidate = { from, to: compareToParam, origin: "deep-link" };
    const normalized = normalizeComparePair(versions, candidate);
    if (normalized) {
      // The route keeps the pair in its normalized order (older first).
      const normalizedFrom = normalized.from ?? EMPTY_BASELINE_COMPARE_PARAM;
      appliedCompareRouteRef.current = `${detail.id}:${normalized.from ?? ""}:${normalized.to}`;
      setComparePair(normalized);
      setCompareStateError(null);
      if (normalizedFrom !== compareFromParam || normalized.to !== compareToParam) {
        setSearchParams((previous) => {
          const next = new URLSearchParams(previous);
          next.set("compareFrom", normalizedFrom);
          next.set("compareTo", normalized.to);
          return next;
        }, { replace: true });
      }
      return;
    }
    const missing = [from, compareToParam].filter((id): id is string =>
      Boolean(id) && !versions.some((entry) => entry.version_id === id));
    if (missing.length > 0 && loadedHistory.next_cursor) {
      // Each loaded page runs this effect again.
      if (!historyLoadError) void loadOlderHistory(missing);
      return;
    }
    setComparePair(null);
    setCompareStateError(
      tShell("diff.invalidComparison", {
        defaultValue: "These versions cannot be compared from this history.",
      }),
    );
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous);
      next.set("tab", "history");
      next.delete("compareFrom");
      next.delete("compareTo");
      return next;
    }, { replace: true });
  }, [compareFromParam, compareToParam, detail.id, historyLoadError, loadOlderHistory, loadedHistory, setSearchParams, tShell, versions]);

  const closeComparison = useCallback(() => {
    setComparePair(null);
    setCompareStateError(null);
    const nextParams = new URLSearchParams(searchParams);
    nextParams.delete("compareFrom");
    nextParams.delete("compareTo");
    appliedCompareRouteRef.current = null;
    if (nextParams.toString() !== searchParams.toString()) {
      setSearchParams(nextParams, { replace: true });
    }
  }, [searchParams, setSearchParams]);

  function changeTab(nextTab: ContextReaderTab) {
    const nextParams = new URLSearchParams(searchParams);
    if (nextTab === "view") {
      nextParams.delete("tab");
    } else {
      nextParams.set("tab", nextTab);
    }
    if (nextTab !== "history") {
      nextParams.delete("compareFrom");
      nextParams.delete("compareTo");
      setComparePair(null);
      setCompareStateError(null);
      appliedCompareRouteRef.current = null;
      setHistoryFocusVersionId(null);
      pendingHistoryFocusRef.current = null;
    }
    if (nextTab !== "children") {
      nextParams.delete(CONTEXT_CHILD_TAB_PAGE_PARAM);
    }
    if (nextParams.toString() !== searchParams.toString()) {
      setSearchParams(nextParams);
    }
  }

  const replaceGraphPayload = useCallback(
    async (query: GraphQueryPayload["query"]) => {
      if (!workspaceId) {
        return;
      }
      const pageId = detail.id;
      graphQueryRef.current = query;
      const scope = { pageScope: graphPageScope, versionId: contextMediaVersionId, query };
      setGraphSession((current) => ({ ...scope, scene: current?.scene ?? null }));
      const previous = graphRequestRef.current;
      previous.controller?.abort();
      const controller = new AbortController();
      const generation = previous.generation + 1;
      graphRequestRef.current = { controller, generation, pageId };
      try {
        const incomingRequest = queryGraph(workspaceId, query, {
          signal: controller.signal,
        });
        // The static view always shows this document's current one-hop scene.
        // Broader scopes, expanded seeds, and history have different budgets
        // and cannot recover the direct relationships they omitted.
        const [incoming, incomingStatic] = await Promise.all([
          incomingRequest,
          query.time?.mode === "current"
            && query.relation_scope === "direct" && query.depth === 1
            && query.seeds.length === 1
            && query.seeds[0].kind === "context_page" && query.seeds[0].id === pageId
            ? incomingRequest
            : queryGraph(workspaceId, contextGraphQuery(pageId), {
                signal: controller.signal,
              }),
        ]);
        const current = graphRequestRef.current;
        if (
          controller.signal.aborted ||
          current.controller !== controller ||
          current.generation !== generation ||
          current.pageId !== pageId
        ) {
          return;
        }
        // Each query replaces the full actor-authorized scene. Relationships
        // and visibility may have changed; never merge with an older payload.
        setGraphSession({ ...scope, scene: { graph: incoming, staticGraph: incomingStatic } });
        setGraphFailed(false);
      } catch (error) {
        const current = graphRequestRef.current;
        // Superseded requests are normal during rapid graph actions. Their
        // transport may still settle after abort, so fence signal + generation.
        if (
          controller.signal.aborted ||
          current.controller !== controller ||
          current.generation !== generation ||
          current.pageId !== pageId
        ) {
          return;
        }
        // A failed scope must also cancel its paired request.
        controller.abort();
        throw error;
      } finally {
        const current = graphRequestRef.current;
        if (
          current.controller === controller &&
          current.generation === generation &&
          current.pageId === pageId
        ) {
          current.controller = null;
        }
      }
    },
    [contextMediaVersionId, detail.id, graphPageScope, setGraphSession, workspaceId],
  );

  useEffect(() => {
    if (!graphRequested || !workspaceId) return;
    let cancelled = false;
    void replaceGraphPayload(graphQueryRef.current ?? contextGraphQuery(detail.id)).catch(() => {
      if (!cancelled) setGraphFailed(true);
    });
    // Same-version reads replace the scene only once the active query succeeds.
    return () => {
      cancelled = true;
    };
  }, [detail.id, detailRevision, graphRequested, replaceGraphPayload, workspaceId]);

  async function expandGraphNode(graphNode: GraphNode) {
    if (
      !workspaceId ||
      !graph ||
      graph.capabilities?.expand === false ||
      graphNode.entity_kind !== "context_page"
    ) {
      return;
    }
    const key = `${graphNode.entity_kind}:${graphNode.entity_id}`;
    if (
      graph.query.seeds.length >= 8 ||
      graph.query.seeds.some((seed) => `${seed.kind}:${seed.id}` === key)
    ) {
      return;
    }
    await replaceGraphPayload({
      ...graph.query,
      cursor: null,
      seeds: [
        ...graph.query.seeds,
        { kind: graphNode.entity_kind, id: graphNode.entity_id },
      ],
    });
  }

  async function collapseGraphNode(graphNode: GraphNode) {
    if (
      !workspaceId ||
      !graph ||
      graph.capabilities?.expand === false ||
      graphNode.entity_kind !== "context_page"
    ) {
      return;
    }
    const key = `${graphNode.entity_kind}:${graphNode.entity_id}`;
    const primarySeed = graph.query.seeds[0];
    if (primarySeed && `${primarySeed.kind}:${primarySeed.id}` === key) {
      return;
    }
    const seeds = graph.query.seeds.filter(
      (seed) => `${seed.kind}:${seed.id}` !== key,
    );
    if (seeds.length === graph.query.seeds.length) {
      return;
    }
    await replaceGraphPayload({
      ...graph.query,
      cursor: null,
      seeds,
    });
  }

  async function changeGraphHistoryMode(mode: GraphHistoryMode) {
    if (!workspaceId || !graph) {
      return;
    }
    await replaceGraphPayload({
      ...contextGraphQuery(detail.id, mode, currentGraphDepthRef.current, currentGraphScopeRef.current),
      seeds: graph.query.seeds,
    });
  }

  async function changeGraphDepth(depth: GraphDepth, relationScope: GraphRelationScope = "neighbors") {
    if (!workspaceId || !graph || graph.history.mode !== "current") return;
    await replaceGraphPayload({
      ...graph.query,
      cursor: null,
      depth,
      relation_scope: relationScope,
    });
  }

  function openPublishedHistory() {
    const versionId = detail.current_published_version_id;
    if (!versionId) {
      return;
    }
    pendingHistoryFocusRef.current = {
      detailId: detail.id,
      versionId,
    };
    setHistoryFocusVersionId(versionId);
    changeTab("history");
  }
  useEffect(() => {
    const pending = pendingHistoryFocusRef.current;
    if (
      tab !== "history" ||
      !historyFocusVersionId ||
      historyLoading ||
      !pending ||
      pending.detailId !== detail.id ||
      pending.versionId !== historyFocusVersionId
    ) {
      return undefined;
    }
    const revision = ++historyFocusRevisionRef.current;
    const frame = window.requestAnimationFrame(() => {
      if (revision !== historyFocusRevisionRef.current) {
        return;
      }
      const row = document.querySelector<HTMLElement>(
        `[data-context-version-id="${historyFocusVersionId}"]`,
      );
      if (row?.isConnected) {
        pendingHistoryFocusRef.current = null;
        row.scrollIntoView({ block: "nearest" });
        row.focus();
      } else if (!loadedHistory?.next_cursor || historyLoadError) {
        pendingHistoryFocusRef.current = null;
        document.getElementById("context-reader-panel-history")?.focus();
      } else if (!historyLoadingOlder) {
        void loadOlderHistory([historyFocusVersionId]);
      }
    });
    return () => {
      historyFocusRevisionRef.current += 1;
      window.cancelAnimationFrame(frame);
    };
  }, [
    detail.id,
    historyFocusVersionId,
    historyLoading,
    historyLoadError,
    historyLoadingOlder,
    loadOlderHistory,
    loadedHistory,
    tab,
  ]);
  // Activity is read the first time its tab opens for a page, not on every
  // page view; the tab shows its count once that load has finished.
  const activityPageKey = `${workspaceId ?? ""}:${detail.id}`;
  const [activityRequestedKey, setActivityRequestedKey] = useState<
    string | null
  >(null);
  useEffect(() => {
    if (tab === "activity") {
      setActivityRequestedKey(activityPageKey);
    }
  }, [activityPageKey, tab]);
  const activityRequested = activityRequestedKey === activityPageKey;
  useEffect(() => {
    let active = true;
    const generation = ++activityLoadGenerationRef.current;
    setActivityItems(null);
    setActivityNextCursor(null);
    setActivityLoadingMore(false);
    setActivityError(null);
    if (!activityRequested) {
      return () => {
        active = false;
      };
    }
    if (!workspaceId) {
      setActivityItems([]);
      return () => {
        active = false;
      };
    }
    void listContextPageActivity(workspaceId, detail.id, {
      period: "all",
      limit: 50,
    })
      .then((data) => {
        if (active && generation === activityLoadGenerationRef.current) {
          setActivityItems(data.items);
          setActivityNextCursor(data.next_cursor);
        }
      })
      .catch(() => {
        if (active && generation === activityLoadGenerationRef.current) {
          setActivityItems([]);
          setActivityError(
            t("reader.activityLoadError", {
              defaultValue: "Could not load this page's activity.",
            }),
          );
        }
      });
    return () => {
      active = false;
    };
  }, [activityRequested, detail.id, workspaceId, t]);

  const loadMoreActivity = useCallback(async () => {
    if (!workspaceId || !activityNextCursor || activityLoadingMore) {
      return;
    }
    const cursor = activityNextCursor;
    const generation = activityLoadGenerationRef.current;
    setActivityLoadingMore(true);
    setActivityError(null);
    try {
      const data = await listContextPageActivity(workspaceId, detail.id, {
        period: "all",
        limit: 50,
        cursor,
      });
      if (generation !== activityLoadGenerationRef.current) {
        return;
      }
      setActivityItems((current) =>
        mergeByKey(current ?? [], data.items, (item) => item.id),
      );
      setActivityNextCursor(data.next_cursor);
    } catch {
      if (generation !== activityLoadGenerationRef.current) {
        return;
      }
      setActivityError(
        t("reader.activityLoadMoreError", {
          defaultValue: "Could not load older page activity.",
        }),
      );
    } finally {
      if (generation === activityLoadGenerationRef.current) {
        setActivityLoadingMore(false);
      }
    }
  }, [activityLoadingMore, activityNextCursor, detail.id, t, workspaceId]);
  const deletedSources = useMemo(
    () => buildDeletedSourceMarks(tombstones, t),
    [tombstones, t],
  );
  const readerVersionNo = readerVersionNumber(detail, loadedHistory);
  const publishedVersionInfo = (detail as ContextDetailWithPublishedVersion)
    .published_version_info;
  const publishedTipId = `context-published-version-tip-${detail.id}`;
  return (
    <section className="feature-section detail-section context-reader">
      <div className="detail-heading">
        <div>
          <h2>{detail.title}</h2>
        </div>
        {/* Page-level actions live in the heading row, the same slot the Agent
            reader uses; the tab strip carries view-scoped actions only. */}
        <div className="detail-heading-actions">
          {canEdit ? (
            <Link
              className="context-reader-header-action context-reader-edit-action icon-button text-button"
              to={`${contextEditHref(workspaceId ?? detail.workspace_id, detail.id)}${detail.version_info?.version_status === "draft" || detail.version_info?.combined_into_version_id ? `?version_id=${encodeURIComponent(detail.version_info.version_id)}` : ""}`}
            >
              <Edit size={16} aria-hidden="true" />
              <span>{t("actions.edit", { defaultValue: "Edit" })}</span>
            </Link>
          ) : null}
          <button
            className="context-reader-header-action context-reader-share-action icon-button text-button"
            onClick={() => setShareOpen(true)}
            type="button"
          >
            <Share2 size={16} aria-hidden="true" />
            <span>{t("share.action")}</span>
          </button>
          {node ? (
            <ContextReaderNodeMenu
              canEdit={canEdit}
              favoriteScope={favoriteScope}
              node={node}
              onCopyNodeLink={onCopyNodeLink}
              onDeleteNode={onDeleteNode}
              onMoveNode={onMoveNode}
              onRenameNode={onRenameNode}
            />
          ) : null}
        </div>
      </div>
      <PageDescription body={detail.body_markdown ?? ""} />
      <div className="reader-meta-row">
        <span className="reader-chip">
          {pageTypeLabel(detail.page_type)}
        </span>
        {(detail.tags ?? []).map((tag) => (
          <span className="reader-chip" key={tag}>#{tag}</span>
        ))}
        {!detail.current_published_version_id ? (
          <span className="reader-chip">
            {t("reader.readersSeeNone", {
              defaultValue: "Not published yet",
            })}
          </span>
        ) : detail.current_published_version_id && readerVersionNo != null ? (
          <span className="context-version-tag-tip-wrap">
            <button
              aria-describedby={publishedTipId}
              aria-label={t("reader.readersSeeVersionAction", {
                defaultValue:
                  "Readers see v{{version}}; open this version in History",
                version: readerVersionNo,
              })}
              className="reader-chip reader-chip-action context-version-tag-tip"
              onClick={openPublishedHistory}
              type="button"
            >
              <span>
                {t("reader.readersSeeVersion", {
                  defaultValue: "Readers see v{{version}}",
                  version: readerVersionNo,
                })}
              </span>
              <span
                aria-hidden="true"
                className="context-version-tag-tip-label"
              >
                <ArrowRight size={13} />
              </span>
            </button>
            <span
              className="context-version-tag-tip-popup"
              id={publishedTipId}
              role="tooltip"
            >
              {t("reader.readersSeeVersionTip", {
                defaultValue:
                  "This is the published snapshot readers receive. Open it in History.",
              })}
              {publishedVersionInfo?.published_at ? (
                <time
                  dateTime={publishedVersionInfo.published_at}
                  title={formatVersionTimestamp(
                    publishedVersionInfo.published_at,
                    "long",
                  )}
                >
                  {` · ${formatVersionTimestamp(publishedVersionInfo.published_at)}`}
                </time>
              ) : null}
            </span>
          </span>
        ) : null}
        {/* The web link follows every later published version, so members see
            that state next to the version readers receive. */}
        {isPublic ? (
          <button
            aria-label={t("reader.webPublishedAction")}
            className="reader-chip reader-chip-action context-web-published-chip"
            onClick={() => setShareOpen(true)}
            type="button"
          >
            <Globe size={13} aria-hidden="true" />
            <span>{t("reader.webPublished")}</span>
          </button>
        ) : null}
        <time
          className="reader-meta-date"
          dateTime={detail.updated_at}
          title={formatVersionTimestamp(detail.updated_at, "long")}
        >
          {formatVersionTimestamp(detail.updated_at)}
        </time>
      </div>
      {canEdit && workspaceId ? (
        <ContextVersionBar
          detail={detail}
          captureOrigin={captureOrigin}
          onChanged={onPageChanged}
          onRefresh={onVersionRefresh}
          settling={settling}
          runTargetWrite={runTargetWrite}
          workspaceId={workspaceId}
        />
      ) : null}
      {detail.block_map_stale ? (
        <StatusBanner tone="warning">
          {t("pages:editor.blockMapStaleWarning")}
        </StatusBanner>
      ) : null}
      <ReaderTabs
        accent="context"
        active={tab}
        ariaLabel={t("reader.ariaLabel", {
          defaultValue: "Context reader views",
        })}
        idBase="context-reader"
        onChange={(nextTab) => changeTab(nextTab as ContextReaderTab)}
        tabs={[
          {
            key: "view",
            label: t("reader.tabs.view", { defaultValue: "View" }),
          },
          {
            key: "history",
            label: t("reader.tabs.history", { defaultValue: "History" }),
            count: loadedHistory?.versions.length ?? 0,
          },
          {
            key: "graph",
            label: t("reader.tabs.graph", { defaultValue: "Graph" }),
            badge: {
              label: tShell("preview.badge", { defaultValue: "Preview" }),
              title: tShell("preview.description", {
                defaultValue: "Labs preview: this feature is still being refined and may change.",
              }),
            },
          },
          {
            key: "activity",
            label: t("reader.tabs.activity", { defaultValue: "Activity" }),
            count: activityItems?.length ?? 0,
          },
          ...(hasChildren
            ? [{
                key: "children",
                label: t("reader.tabs.children", { defaultValue: "Children" }),
                count: directChildren.length,
              }]
            : []),
        ]}
      />
      {tab === "view" ? (
        <div
          id="context-reader-panel-view"
          role="tabpanel"
          aria-labelledby="context-reader-tab-view"
          tabIndex={0}
        >
          <PageProperties body={detail.body_markdown ?? ""} />
          {detail.body_markdown || detail.references?.length ? (
            <MarkdownView
              body={detail.body_markdown ?? ""}
              references={detail.references}
              resolveContextMediaAsset={resolveContextMediaAsset}
              stripLeadingHeading={detail.title}
              deletedSources={deletedSources}
              wikilinkTargets={detail.wikilink_targets}
              linkTargets={detail.link_targets}
              workspaceId={workspaceId}
            />
          ) : (
            <div className="empty-state">
              {t("reader.noBody", { defaultValue: "No body" })}
            </div>
          )}
        </div>
      ) : null}
      {tab === "children" && node ? (
        <div
          id="context-reader-panel-children"
          role="tabpanel"
          aria-labelledby="context-reader-tab-children"
          tabIndex={0}
        >
          <ContextChildrenIndex
            node={node}
            nodes={nodes}
            onSelectNode={onSelectNode}
            workspaceId={workspaceId}
          />
        </div>
      ) : null}
      {tab === "history" ? (
        <div
          id="context-reader-panel-history"
          role="tabpanel"
          aria-labelledby="context-reader-tab-history"
          tabIndex={0}
        >
          {historyError ? <TreeSectionRetry message={historyError} onRetry={onHistoryRetry} /> : null}
          {historyLoading ? <RouteLoading label={t("history.loading")} /> : null}
          {loadedHistory ? (
            <ContextHistory
              canEdit={canEdit}
              comparePair={comparePair}
              compareStateError={compareStateError}
              detail={detail}
              history={loadedHistory}
              historyLoadError={historyLoadError}
              historyLoadingOlder={historyLoadingOlder}
              highlightedVersionId={historyFocusVersionId}
              onCloseCompare={closeComparison}
              onCompare={(entry) => void openHistoryComparison(entry)}
              onComparePair={openComparison}
              onLoadOlder={() => void loadOlderHistory()}
              captureOrigin={captureOrigin}
              onVersionRefresh={onVersionRefresh}
              settling={settling}
              runTargetWrite={runTargetWrite}
              onPageChanged={onPageChanged}
              workspaceId={workspaceId}
            />
          ) : null}
        </div>
      ) : null}
      {graphRequested ? (
        <div
          hidden={tab !== "graph"}
          id="context-reader-panel-graph"
          role="tabpanel"
          aria-labelledby="context-reader-tab-graph"
          tabIndex={0}
        >
          {graphFailed && !graph ? (
            <StatusBanner tone="warning">
              {t("neighbors.graphLoadError", {
                defaultValue: "Graph could not be loaded.",
              })}
            </StatusBanner>
          ) : graph && staticGraph ? (
            <GraphView
              key={detail.id}
              active={tab === "graph"}
              onCollapse={collapseGraphNode}
              onDepthChange={changeGraphDepth}
              onRefresh={() => replaceGraphPayload(graph.query)}
              onExpand={expandGraphNode}
              onHistoryModeChange={changeGraphHistoryMode}
              payload={graph}
              staticPayload={staticGraph}
              workspaceId={workspaceId}
              workspaceGraphHref={
                labsPreferences.knowledgeMap && workspaceGraph.enabled
                  ? (graphNode) => {
                      // The Workspace Knowledge Map is published-head only.
                      // For the current Context page we have authoritative
                      // publication state, so do not create a link that its
                      // destination must fail to represent.
                      if (
                        graphNode.entity_kind === "context_page" &&
                        graphNode.entity_id === detail.id &&
                        !detail.current_published_version_id
                      ) {
                        return null;
                      }
                      const focusId = workspaceGraphFocusId(graphNode);
                      return focusId
                        ? `${workspacePath(workspaceId ?? detail.workspace_id, "graph")}?focus=${encodeURIComponent(focusId)}`
                        : null;
                    }
                  : undefined
              }
            />
          ) : (
            <p className="inspector-empty-copy">
              {t("neighbors.graphLoading", { defaultValue: "Loading graph..." })}
            </p>
          )}
        </div>
      ) : null}
      {tab === "activity" ? (
        <div
          id="context-reader-panel-activity"
          role="tabpanel"
          aria-labelledby="context-reader-tab-activity"
          tabIndex={0}
        >
          <ContextActivity
            workspaceId={workspaceId}
            error={activityError}
            items={activityItems}
            loadingMore={activityLoadingMore}
            nextCursor={activityNextCursor}
            onLoadMore={() => void loadMoreActivity()}
          />
        </div>
      ) : null}
      {shareOpen ? (
        <ContextShareDialog
          canPublish={
            canEdit &&
            (workspaceContext?.selectedWorkspace?.visibility === "public" ||
              workspaceContext?.selectedWorkspace?.role === "owner")
          }
          canUnpublish={canEdit}
          detail={detail}
          isPublic={isPublic}
          settling={settling(detail.id)}
          runTargetWrite={runTargetWrite}
          onClose={() => setShareOpen(false)}
          captureOrigin={captureOrigin}
          onPublicChange={onPublicChange}
          workspaceId={workspaceId}
          workspaceSlug={workspaceContext?.workspaceSlug ?? null}
          workspaceVisibility={
            workspaceContext?.selectedWorkspace?.visibility ?? null
          }
        />
      ) : null}
    </section>
  );
}

function ContextShareDialog({
  canPublish,
  canUnpublish,
  detail,
  isPublic,
  settling,
  runTargetWrite,
  onClose,
  captureOrigin,
  onPublicChange,
  workspaceId,
  workspaceSlug,
  workspaceVisibility,
}: {
  canPublish: boolean;
  canUnpublish: boolean;
  detail: ContextPageDetail;
  isPublic: boolean;
  settling: boolean;
  runTargetWrite: RunTargetWrite;
  onClose: () => void;
  captureOrigin: () => Origin;
  onPublicChange: (origin: Origin) => SettlementReads;
  workspaceId: string | null;
  workspaceSlug: string | null;
  workspaceVisibility: string | null;
}) {
  const { t } = useTranslation("context");
  const [copyFeedback, setCopyFeedback] = useState<CopyTextDetailedResult | null>(null);
  const [savingPublicAccess, setSavingPublicAccess] = useState(false);
  const workspaceLinkRef = useRef<HTMLElement | null>(null);
  const workspacePath = `/workspaces/${workspaceId}/context/pages/${detail.id}`;
  const workspaceUrl =
    typeof window === "undefined"
      ? workspacePath
      : `${window.location.origin}${workspacePath}`;
  const workspaceIsPublic = workspaceVisibility === "public";
  const hasPublishedVersion = Boolean(detail.current_published_version_id);
  const publishedVersionInfo = (detail as ContextDetailWithPublishedVersion)
    .published_version_info;
  const publishDisabledReason = !workspaceSlug
    ? t("share.workspaceUnavailable")
    : !hasPublishedVersion
      ? t("share.publishVersionFirst")
      : null;

  useEffect(() => {
    if (!copyFeedback) {
      return undefined;
    }
    const timer = window.setTimeout(
      () => setCopyFeedback(null),
      copyFeedback.status === "copied" ? 1800 : 5000,
    );
    return () => window.clearTimeout(timer);
  }, [copyFeedback]);

  async function copyWorkspaceLink() {
    setCopyFeedback(
      await copyTextWithReason(workspaceUrl, workspaceLinkRef.current),
    );
  }

  function requestClose() {
    if (!savingPublicAccess) {
      onClose();
    }
  }

  return (
    <Dialog
      className="context-share-dialog"
      dismissible={!savingPublicAccess}
      labelledBy="context-share-dialog-title"
      onClose={requestClose}
      closeLabel={t("share.closeDialog")}
      title={t("share.title", { title: detail.title })}
    >
      <section className="context-share-section">
        <h3>{t("share.workspaceLink.title")}</h3>
        <p>{t("share.workspaceLink.description")}</p>
        <div className="context-share-link-row">
          <code ref={workspaceLinkRef} title={workspaceUrl}>
            {workspacePath}
          </code>
          <button
            className="icon-button text-button"
            onClick={() => void copyWorkspaceLink()}
            type="button"
          >
            <Copy size={14} aria-hidden="true" />
            <span>{t("share.workspaceLink.copy")}</span>
          </button>
        </div>
        {copyFeedback ? (
          <span className="reader-action-status" role="status">
            {copyFeedback.status === "copied"
              ? t("share.copy.copied")
              : copyFeedback.status === "selected"
                ? t("share.copy.selected")
                : t(`share.copy.reasons.${copyFeedback.reason ?? "selection"}`)}
          </span>
        ) : null}
      </section>

      <section className="context-share-section context-share-section--web">
        <h3>{t("share.web.title")}</h3>
        <p>{t("share.web.description")}</p>
        <div className="context-share-prerequisites">
          <div>
            <span>{t("share.web.exposureScope")}</span>
            <strong data-ready="true">
              {workspaceIsPublic
                ? t("share.web.indexedScope")
                : t("share.web.unlistedScope")}
            </strong>
          </div>
          <div>
            <span>{t("share.web.publishedVersion")}</span>
            <strong data-ready={hasPublishedVersion}>
              {hasPublishedVersion ? t("share.ready") : t("share.required")}
            </strong>
          </div>
        </div>
        {detail.latest_draft_version_id && hasPublishedVersion ? (
          <p className="context-share-draft-note">{t("share.web.draftNote")}</p>
        ) : null}
        {!canPublish ? (
          <p className="context-share-editor-note">
            {workspaceIsPublic
              ? t("share.web.editorOnly")
              : t("share.web.ownerOnlyUnlisted")}
          </p>
        ) : null}
        <PagePublicShareControl
          canPublish={canPublish}
          canUnpublish={canUnpublish}
          isPublic={isPublic}
          disabled={settling}
          runWrite={async (request) => {
            const origin = captureOrigin();
            await runTargetWrite(origin, detail.id, undefined, request, () => onPublicChange(origin));
          }}
          onSavingChange={setSavingPublicAccess}
          pageId={detail.id}
          publishDisabledReason={canPublish ? publishDisabledReason : null}
          publishedVersionId={detail.current_published_version_id}
          publishedVersionNo={publishedVersionInfo?.version_no ?? null}
          slug={detail.slug}
          workspaceId={workspaceId}
          workspaceSlug={workspaceSlug}
          workspaceVisibility={workspaceVisibility}
        />
      </section>

    </Dialog>
  );
}

function ContextReaderNodeMenu({
  canEdit,
  favoriteScope,
  node,
  onCopyNodeLink,
  onDeleteNode,
  onMoveNode,
  onRenameNode,
}: {
  canEdit: boolean;
  favoriteScope?: TreeFavoriteScope;
  node: TreeNodePayload;
  onCopyNodeLink: (node: TreeNodePayload) => Promise<CopyTextDetailedResult>;
  onDeleteNode?: (node: TreeNodePayload) => void;
  onMoveNode?: (node: TreeNodePayload) => void;
  onRenameNode?: (node: TreeNodePayload) => void;
}) {
  const { t } = useTranslation("context");
  const { t: tTree } = useTranslation("tree");
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const [menuPosition, setMenuPosition] = useState<{
    left: number;
    top: number;
  } | null>(null);
  const [actionStatus, setActionStatus] = useState<{
    message: string;
    timeoutMs: number;
  } | null>(null);
  // The rail and this menu share one favorite store, so a toggle here also
  // updates the rail star and vice versa.
  const favoriteSnapshot = useSyncExternalStore(
    subscribeTreeFavorites,
    getTreeFavoriteSnapshot,
  );
  const canFavorite = Boolean(favoriteScope && favoriteTargetKind(node));
  const favorite =
    favoriteScope && canFavorite
      ? favoriteSnapshot.get(treeFavoriteKey(favoriteScope, node))
      : undefined;
  const menuNode = favorite ? { ...node, is_favorite: favorite.isFavorite } : node;

  useEffect(() => {
    if (!actionStatus) {
      return undefined;
    }
    const timeout = window.setTimeout(
      () => setActionStatus(null),
      actionStatus.timeoutMs,
    );
    return () => window.clearTimeout(timeout);
  }, [actionStatus]);

  function openMenu() {
    const rect = triggerRef.current?.getBoundingClientRect();
    if (!rect) {
      return;
    }
    const menuWidth = 188;
    const left = Math.max(
      8,
      Math.min(window.innerWidth - menuWidth - 8, rect.right - menuWidth),
    );
    setMenuPosition({ left, top: rect.bottom + 6 });
  }

  // The menu renders in a portal and takes focus with it when it closes.
  // Focus goes back to its button, unless the user already moved it elsewhere.
  function closeMenu() {
    setMenuPosition(null);
    window.requestAnimationFrame(() => {
      if (!document.activeElement || document.activeElement === document.body) {
        triggerRef.current?.focus({ preventScroll: true });
      }
    });
  }

  function handleAction(action: TreeNodeContextMenuAction) {
    if (
      action.type === "rename" ||
      action.type === "move" ||
      action.type === "delete"
    ) {
      // A dialog remembers the focused element, so hand it the button first.
      setMenuPosition(null);
      triggerRef.current?.focus({ preventScroll: true });
      if (action.type === "rename") onRenameNode?.(action.node);
      else if (action.type === "move") onMoveNode?.(action.node);
      else onDeleteNode?.(action.node);
      return;
    }
    closeMenu();
    if (action.type === "favorite") {
      if (favoriteScope) {
        setActionStatus(null);
        void toggleTreeFavorite(favoriteScope, action.node).catch(() =>
          setActionStatus({
            message: tTree("favorite.failed", { title: action.node.title }),
            timeoutMs: 5000,
          }),
        );
      }
      return;
    }
    if (action.type === "copy-link") {
      void onCopyNodeLink(action.node).then((result) =>
        setActionStatus({
          message:
            result.status === "copied"
              ? t("actions.linkCopied")
              : result.status === "selected"
                ? t("actions.linkSelected")
                : t(`actions.linkCopyReasons.${result.reason ?? "selection"}`),
          timeoutMs: result.status === "copied" ? 1800 : 5000,
        }),
      );
    }
  }

  return (
    <>
      <button
        aria-expanded={Boolean(menuPosition)}
        aria-haspopup="menu"
        aria-label={t("actions.morePageActions", {
          defaultValue: "More page actions",
        })}
        className="context-reader-header-action context-reader-more-action icon-button"
        ref={triggerRef}
        type="button"
        onClick={() => (menuPosition ? setMenuPosition(null) : openMenu())}
      >
        <MoreHorizontal size={16} aria-hidden="true" />
      </button>
      {actionStatus ? (
        <span className="reader-action-status" role="status">
          {actionStatus.message}
        </span>
      ) : null}
      {menuPosition ? (
        <TreeNodeContextMenu
          canCopyLink
          canCreateFolder={false}
          canCreatePage={false}
          canDelete={canEdit && !node.is_system_node}
          canFavorite={canFavorite}
          canMove={canEdit && !node.is_system_node}
          canRename={canEdit}
          favoritePending={Boolean(favorite?.pending)}
          node={menuNode}
          position={menuPosition}
          onAction={handleAction}
          onClose={closeMenu}
        />
      ) : null}
    </>
  );
}

function readerVersionNumber(
  detail: ContextPageDetail,
  history: ContextChangeHistory | null,
): number | null {
  const publishedInfo = (detail as ContextDetailWithPublishedVersion)
    .published_version_info;
  if (publishedInfo && typeof publishedInfo.version_no === "number") {
    return publishedInfo.version_no;
  }
  const publishedId = detail.current_published_version_id;
  if (!publishedId) {
    return null;
  }
  if (
    detail.version_info?.version_id === publishedId &&
    typeof detail.version_info.version_no === "number"
  ) {
    return detail.version_info.version_no;
  }
  const match = history?.versions.find(
    (entry) => entry.version_id === publishedId,
  );
  return match?.version_no ?? null;
}

function ContextActivity({
  workspaceId,
  error,
  items,
  loadingMore,
  nextCursor,
  onLoadMore,
}: {
  workspaceId: string | null;
  error: string | null;
  items: ActivityItem[] | null;
  loadingMore: boolean;
  nextCursor: string | null;
  onLoadMore: () => void;
}) {
  const { t, i18n } = useTranslation("context");
  if (items === null) {
    return (
      <div className="wiki-empty">
        {t("reader.activityLoading", { defaultValue: "Loading activity" })}
      </div>
    );
  }
  const sortedItems = [...items].sort((left, right) =>
    right.created_at.localeCompare(left.created_at),
  );
  const dayFormatter = new Intl.DateTimeFormat(i18n.language, {
    dateStyle: "long",
  });
  const groupedItems = new Map<string, ActivityItem[]>();
  sortedItems.forEach((item) => {
    const date = new Date(item.created_at);
    const key = Number.isNaN(date.getTime())
      ? t("reader.activityUnknownDate", { defaultValue: "Date unavailable" })
      : dayFormatter.format(date);
    groupedItems.set(key, [...(groupedItems.get(key) ?? []), item]);
  });
  return (
    <div className="context-page-activity">
      {error ? <StatusBanner tone="warning">{error}</StatusBanner> : null}
      {sortedItems.length === 0 && !error ? (
        <div className="wiki-empty">
          {t("reader.activityEmpty", {
            defaultValue: "Nothing has happened to this page yet.",
          })}
        </div>
      ) : sortedItems.length > 0 ? (
        <div
          aria-label={t("reader.activityListLabel", {
            defaultValue: "Page activity",
          })}
          className="context-activity-days"
          role="region"
        >
          {[...groupedItems.entries()].map(([day, dayItems]) => (
            <section
              aria-labelledby={`context-activity-day-${dayItems[0].id}`}
              key={day}
            >
              <h3 id={`context-activity-day-${dayItems[0].id}`}>{day}</h3>
              <ul
                aria-label={t("reader.activityListLabel", {
                  defaultValue: "Page activity",
                })}
                className="context-activity-card-list"
              >
                {dayItems.map((item) => (
                  <li key={item.id}>
                    <ActivityEventCard item={item} workspaceId={workspaceId} />
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      ) : null}
      {nextCursor ? (
        <div className="context-activity-load-more">
          <button
            aria-busy={loadingMore}
            className="text-button"
            disabled={loadingMore}
            onClick={onLoadMore}
            type="button"
          >
            {loadingMore
              ? t("reader.activityLoadingOlder", {
                  defaultValue: "Loading older activity",
                })
              : t("reader.activityLoadOlder", {
                  defaultValue: "Load older activity",
                })}
          </button>
        </div>
      ) : null}
    </div>
  );
}

function ContextHomeRecentRow({
  page,
  onSelect,
}: {
  page: ContextPageSummary;
  onSelect: (pageId: string) => void;
}) {
  const { t } = useTranslation("context");
  const showDraftBadge =
    Boolean(page.latest_draft_version_id) && page.lifecycle_status !== "draft";

  return (
    <button
      aria-pressed={false}
      className="entity-row selectable-row"
      onClick={() => onSelect(page.id)}
      type="button"
    >
      <FileText size={16} aria-hidden="true" />
      <div>
        <strong>{page.title}</strong>
        <p>{page.slug}</p>
      </div>
      <span>{pageTypeLabel(page.page_type)}</span>
      <span className="row-badges">
        <StatusPill status={page.lifecycle_status} compact />
        {showDraftBadge ? (
          <StatusPill
            status="draft"
            compact
            label={t("list.draftIndicator", {
              defaultValue: "Unpublished draft",
            })}
          />
        ) : null}
      </span>
    </button>
  );
}

function orderedContextChildren(
  nodes: TreeNodePayload[],
  parentId: string,
): TreeNodePayload[] {
  return nodes
    .filter((candidate) => candidate.parent_id === parentId)
    .sort((left, right) => {
      const section = left.section.localeCompare(right.section);
      if (section !== 0) return section;
      const sortKey = String(left.sort_key ?? "").localeCompare(
        String(right.sort_key ?? ""),
        undefined,
        { numeric: true },
      );
      if (sortKey !== 0) return sortKey;
      const title = left.title.localeCompare(right.title, undefined, {
        sensitivity: "base",
      });
      return title !== 0 ? title : left.id.localeCompare(right.id);
    });
}

function useContextChildPage(totalItems: number, pageParam: string, childrenLoaded = true) {
  const [searchParams, setSearchParams] = useSearchParams();
  const totalPages = Math.max(
    1,
    Math.ceil(totalItems / CONTEXT_CHILD_PAGE_SIZE),
  );
  const rawPageParam = searchParams.get(pageParam);
  const validRawPage = rawPageParam
    ? /^[1-9]\d*$/.test(rawPageParam)
    : true;
  const requestedPage = validRawPage
    ? Number.parseInt(rawPageParam ?? "1", 10)
    : 1;
  const page = Math.min(requestedPage, totalPages);

  useEffect(() => {
    const canonicalPageParam = page === 1 ? null : String(page);
    if (!childrenLoaded || rawPageParam === canonicalPageParam) {
      return;
    }
    const next = new URLSearchParams(searchParams);
    if (page === 1) {
      next.delete(pageParam);
    } else {
      next.set(pageParam, String(page));
    }
    setSearchParams(next, { replace: true });
  }, [childrenLoaded, page, pageParam, rawPageParam, searchParams, setSearchParams]);

  const setPage = useCallback(
    (nextPage: number) => {
      const clamped = Math.min(Math.max(1, nextPage), totalPages);
      const next = new URLSearchParams(searchParams);
      if (clamped === 1) {
        next.delete(pageParam);
      } else {
        next.set(pageParam, String(clamped));
      }
      setSearchParams(next);
    },
    [pageParam, searchParams, setSearchParams, totalPages],
  );

  return { page, setPage, totalPages };
}

function paginationWindow(
  page: number,
  totalPages: number,
): Array<number | "ellipsis"> {
  if (totalPages <= 7) {
    return Array.from({ length: totalPages }, (_, index) => index + 1);
  }
  const candidates = new Set([1, totalPages, page - 1, page, page + 1]);
  const pages = [...candidates]
    .filter((candidate) => candidate >= 1 && candidate <= totalPages)
    .sort((left, right) => left - right);
  const result: Array<number | "ellipsis"> = [];
  pages.forEach((candidate, index) => {
    const previous = pages[index - 1];
    if (previous !== undefined && candidate - previous > 1) {
      result.push("ellipsis");
    }
    result.push(candidate);
  });
  return result;
}

function ContextChildrenPagination({
  page,
  setPage,
  totalItems,
  totalPages,
}: {
  page: number;
  setPage: (page: number) => void;
  totalItems: number;
  totalPages: number;
}) {
  const { t } = useTranslation("context");
  const statusRef = useRef<HTMLParagraphElement | null>(null);
  const previousPageRef = useRef(page);
  useEffect(() => {
    if (previousPageRef.current !== page) {
      previousPageRef.current = page;
      statusRef.current?.focus();
    }
  }, [page]);
  if (totalItems <= CONTEXT_CHILD_PAGE_SIZE) {
    return null;
  }
  const start = (page - 1) * CONTEXT_CHILD_PAGE_SIZE + 1;
  const end = Math.min(page * CONTEXT_CHILD_PAGE_SIZE, totalItems);
  return (
    <div className="context-children-pagination">
      <p
        aria-live="polite"
        className="context-children-pagination-status"
        ref={statusRef}
        tabIndex={-1}
      >
        {t("children.showingRange", {
          defaultValue: "Showing {{start}}–{{end}} of {{total}}",
          start,
          end,
          total: totalItems,
        })}
      </p>
      <nav
        aria-label={t("children.paginationLabel", {
          defaultValue: "Children pagination",
        })}
      >
        <button
          className="icon-button text-button"
          disabled={page === 1}
          onClick={() => setPage(page - 1)}
          type="button"
        >
          {t("children.previous", { defaultValue: "Previous" })}
        </button>
        {paginationWindow(page, totalPages).map((entry, index) =>
          entry === "ellipsis" ? (
            <span aria-hidden="true" key={`ellipsis-${index}`}>
              …
            </span>
          ) : (
            <button
              aria-current={entry === page ? "page" : undefined}
              aria-label={t("children.pageLabel", {
                defaultValue: "Page {{page}}",
                page: entry,
              })}
              className="numeric-pagination__page"
              key={entry}
              onClick={() => setPage(entry)}
              type="button"
            >
              {entry}
            </button>
          ),
        )}
        <button
          className="icon-button text-button"
          disabled={page === totalPages}
          onClick={() => setPage(page + 1)}
          type="button"
        >
          {t("children.next", { defaultValue: "Next" })}
        </button>
      </nav>
    </div>
  );
}

function ContextFolderSummaryCard({
  childrenLoaded,
  ...props
}: ComponentProps<typeof FolderSummaryCard> & { childrenLoaded: boolean }) {
  const children = useMemo(
    () => orderedContextChildren(props.nodes, props.node.id),
    [props.node.id, props.nodes],
  );
  const { page, setPage, totalPages } = useContextChildPage(
    children.length,
    CONTEXT_FOLDER_CHILD_PAGE_PARAM,
    childrenLoaded,
  );
  const start = (page - 1) * CONTEXT_CHILD_PAGE_SIZE;
  const visibleChildren = children.slice(
    start,
    start + CONTEXT_CHILD_PAGE_SIZE,
  );
  const folderCount = children.filter(
    (child) => child.node_kind === "folder",
  ).length;
  return (
    <FolderSummaryCard
      {...props}
      nodes={visibleChildren}
      totalChildCounts={{
        folders: folderCount,
        pages: children.length - folderCount,
      }}
      footer={
        children.length > CONTEXT_CHILD_PAGE_SIZE ? (
          <ContextChildrenPagination
            page={page}
            setPage={setPage}
            totalItems={children.length}
            totalPages={totalPages}
          />
        ) : undefined
      }
    />
  );
}

export function ContextChildrenIndex({
  node,
  nodes,
  onSelectNode,
  workspaceId,
}: {
  node: TreeNodePayload;
  nodes: TreeNodePayload[];
  onSelectNode: (node: TreeNodePayload) => void;
  workspaceId: string | null;
}) {
  const { t } = useTranslation("context");
  const children = useMemo(
    () => orderedContextChildren(nodes, node.id),
    [node.id, nodes],
  );
  const { page, setPage, totalPages } = useContextChildPage(
    children.length,
    CONTEXT_CHILD_TAB_PAGE_PARAM,
  );
  if (children.length === 0) {
    return null;
  }
  const start = (page - 1) * CONTEXT_CHILD_PAGE_SIZE;
  const visibleChildren = children.slice(
    start,
    start + CONTEXT_CHILD_PAGE_SIZE,
  );
  return (
    <section
      aria-labelledby={`context-children-${node.id}`}
      className="context-children-index detail-section"
    >
      <div className="detail-heading">
        <div>
          <p className="eyebrow">
            {t("children.eyebrow", { defaultValue: "Direct index" })}
          </p>
          <h3 id={`context-children-${node.id}`}>
            {t("children.title", { defaultValue: "Children" })}
          </h3>
        </div>
        <StatusPill
          status={t("children.count", {
            count: children.length,
            defaultValue: "{{count}} children",
          })}
        />
      </div>
      <p className="folder-summary-text">
        {t("children.description", {
          defaultValue:
            "Open a direct child page or folder from this page's index.",
        })}
      </p>
      {workspaceId ? (
        <TreeIndexPreview
          loadIndexPreview={() => fetchTreeNodeIndexPreview(workspaceId, node.id)}
          nodeId={node.id}
          nodes={nodes}
          workspaceId={workspaceId}
        />
      ) : null}
      <div className="folder-child-list">
        {visibleChildren.map((child) => (
          <button
            aria-label={child.title}
            className="folder-child-row"
            key={child.id}
            onClick={() => onSelectNode(child)}
            type="button"
          >
            {child.node_kind === "folder" ? (
              <Folder size={16} aria-hidden="true" />
            ) : (
              <FileText size={16} aria-hidden="true" />
            )}
            <div>
              <strong>{child.title}</strong>
              <p>
                {child.nav_summary ??
                  (child.node_kind === "folder"
                    ? t("children.folderChildCount", {
                        count: child.children_count,
                        defaultValue: "{{count}} direct children",
                      })
                    : [
                        child.target_meta?.page_type
                          ? pageTypeLabel(child.target_meta.page_type)
                          : null,
                        child.target_meta?.lifecycle_status
                          ? domainLabel(
                              "context",
                              "lifecycleStatus",
                              child.target_meta.lifecycle_status,
                            )
                          : null,
                      ]
                        .filter(Boolean)
                        .join(" · "))}
              </p>
            </div>
            <StatusPill
              compact
              label={domainLabel(
                "context",
                "nodeKind",
                child.target_kind ?? child.node_kind,
              )}
              status={child.target_kind ?? child.node_kind}
            />
          </button>
        ))}
      </div>
      {children.length > CONTEXT_CHILD_PAGE_SIZE ? (
        <footer className="folder-summary-footer">
          <ContextChildrenPagination
            page={page}
            setPage={setPage}
            totalItems={children.length}
            totalPages={totalPages}
          />
        </footer>
      ) : null}
    </section>
  );
}

export function ContextHistory({
  canEdit,
  comparePair,
  compareStateError,
  detail,
  history,
  historyLoadError,
  historyLoadingOlder,
  highlightedVersionId,
  onCloseCompare,
  onCompare,
  onComparePair,
  onLoadOlder,
  captureOrigin,
  onVersionRefresh,
  settling,
  runTargetWrite,
  onPageChanged,
  workspaceId,
}: {
  canEdit: boolean;
  comparePair: ComparePair | null;
  compareStateError: string | null;
  detail: ContextPageDetail;
  history: ContextChangeHistory | null;
  historyLoadError: string | null;
  historyLoadingOlder: boolean;
  highlightedVersionId?: string | null;
  onCloseCompare: () => void;
  onCompare: (entry: VersionEntry) => void;
  onComparePair: (candidate: CompareCandidate) => void;
  onLoadOlder: () => void;
  captureOrigin: () => Origin;
  onVersionRefresh: (origin: Origin) => void;
  settling: (targetId: string, versionId?: string) => boolean;
  runTargetWrite: RunTargetWrite;
  onPageChanged: ContextPageChange;
  workspaceId: string | null;
}) {
  const { t } = useTranslation("context");
  const { t: tShell } = useTranslation("shell");
  const [restoreError, setRestoreError] = useState<string | null>(null);
  const [restoreVersionId, setRestoreVersionId] = useState<string | null>(null);
  // One restore at a time across the whole list, not just per row.
  const navigate = useNavigate();
  const [discardVersionId, setDiscardVersionId] = useState<string | null>(null);
  const [discarding, setDiscarding] = useState(false);
  const versions = useMemo(() => history?.versions ?? [], [history?.versions]);
  const versionNodes = useMemo(() => contextHistoryNodes(versions), [versions]);
  const historyComplete = !history?.next_cursor;
  const historyGraph = useMemo(
    () =>
      buildHistoryGraph(versionNodes, {
        // Page-level ids, not row flags: the trunk has to be known before the
        // page holding its head is loaded, or Load older would re-seat rows.
        headCandidateIds: [
          detail.latest_draft_version_id,
          detail.current_published_version_id,
          detail.visible_version_id,
        ],
        complete: historyComplete,
        allowParentsAbove: true,
      }),
    [
      detail.current_published_version_id,
      detail.latest_draft_version_id,
      detail.visible_version_id,
      historyComplete,
      versionNodes,
    ],
  );
  const loadDiff = useCallback(
    (pair: ComparePair, signal: AbortSignal) =>
      workspaceId
        ? diffPageVersions(workspaceId, detail.id, pair.from, pair.to, {
            signal,
          })
        : Promise.reject(new Error("No workspace")),
    [detail.id, workspaceId],
  );
  const {
    diff,
    error: diffError,
    loadingVersionId: diffLoadingVersionId,
  } = useVersionPairDiff(
    workspaceId ? comparePair : null,
    loadDiff,
    tShell("history.failedChanges", {
      defaultValue: "Failed to load changes",
    }),
  );
  const newestVersion = versionNodes.reduce<VersionEntry | null>(
    (newest, node) =>
      newest === null || node.versionNo > newest.version_no
        ? node.entry
        : newest,
    null,
  );
  const comparedVersion =
    versions.find((entry) => entry.version_id === comparePair?.to) ?? null;
  const publishedVersion =
    versions.find(
      (entry) =>
        versionBooleanField(entry, "is_published_head") ||
        versionBooleanField(entry, "is_current_published"),
    ) ?? null;
  const visibleHeadVersionId = versions.find((entry) =>
    versionBooleanField(entry, "is_visible_head"),
  )?.version_id;
  const crossesLineage = comparePairCrossesLineage(versions, comparePair);
  const restoreSettling = settling(detail.id);
  useEffect(() => {
    setRestoreError(null);
    setRestoreVersionId(null);
    setDiscardVersionId(null);
  }, [detail.id]);
  useEffect(() => {
    setRestoreError(null);
  }, [comparePair]);

  function closeCompareVersion() {
    setRestoreError(null);
    onCloseCompare();
  }

  async function restoreVersion(entry: VersionEntry) {
    // Restoring the version you are already on just stacks an identical one.
    // That is the edit head (is_current), not the default-read version.
    if (versionBooleanField(entry, "is_current") || !workspaceId || restoreSettling) {
      return;
    }
    const ok = window.confirm(
      t("history.restoreConfirm", {
        version: entry.version_no,
        defaultValue:
          "Restore v{{version}} as a new draft? The published version stays unchanged.",
      }),
    );
    if (!ok) {
      return;
    }
    const origin = captureOrigin();
    try {
      await runTargetWrite(origin, detail.id, undefined, async () => {
        setRestoreError(null);
        setRestoreVersionId(entry.version_id);
        try {
          await restorePageVersion(workspaceId, detail.id, entry.version_id);
        } finally {
          setRestoreVersionId(null);
        }
      }, () => {
        return onPageChanged(origin, "restore", t("history.restored", { version: entry.version_no }));
      });
    } catch (exc) {
      setRestoreError(apiErrorMessage(exc, t("history.failedRestore", {
        defaultValue: "Failed to restore version",
      })));
    }
  }

  // A finished commit is a starting point: the editor opens it, and the first
  // saved change starts a draft whose first parent is that commit.
  function startFrom(entry: VersionEntry) {
    if (!workspaceId) return;
    navigate(`${contextEditHref(workspaceId, detail.id)}?start_from=${encodeURIComponent(entry.version_id)}`);
  }

  // Edit opens the latest draft that contains the published version; any
  // other open draft is edited by choosing it here.
  function editDraft(entry: VersionEntry) {
    if (!workspaceId) return;
    navigate(`${contextEditHref(workspaceId, detail.id)}?version_id=${encodeURIComponent(entry.version_id)}`);
  }

  // Discarding the draft on screen returns to the published version, as the
  // version bar does; discarding another one keeps the version on screen.
  async function discardDraft(versionId: string) {
    if (!workspaceId) return;
    const shown = Boolean(detail.draft) && detail.version_info?.version_id === versionId;
    const origin = captureOrigin();
    try {
      await runTargetWrite(origin, detail.id, versionId, async () => {
        setRestoreError(null);
        setDiscarding(true);
        try {
          await discardPageEdit(workspaceId, detail.id, versionId);
        } finally {
          setDiscarding(false);
        }
      }, () => {
        setDiscardVersionId(null);
        return onPageChanged(origin, shown ? "default" : "current");
      });
    } catch (exc) {
      setDiscardVersionId(null);
      setRestoreError(apiErrorMessage(exc, t("drafts.actionError")));
      // The draft may have closed meanwhile: show History as it is now.
      onVersionRefresh(origin);
    }
  }

  function renderCard(row: HistoryGraphRow<VersionEntry>) {
    const { entry } = row;
    const historyStatus = entry.history_status ?? "state_inconsistent";
    const closedReason = entry.closed_reason ?? null;
    const presentation = contextHistoryPresentation(historyStatus, closedReason);
    const comparing = comparePair?.to === entry.version_id;
    const isCurrent = versionBooleanField(entry, "is_current");
    const isLatestDraft =
      versionBooleanField(entry, "is_draft_head") ||
      versionBooleanField(entry, "is_latest_draft");
    const reviewStatus = versionStringField(entry, "review_status");
    const priorRelation = row.node.parentRelation;
    return (
      <HistoryCard
        actions={
          <>
            {canEdit &&
            !comparing &&
            !isCurrent &&
            !isLatestDraft ? (
              <HistoryActionButton
                accessibleLabel={t("history.restore", {
                  defaultValue: "Restore this version",
                })}
                busy={restoreVersionId === entry.version_id}
                disabled={restoreSettling}
                icon={RotateCcw}
                label={
                  restoreVersionId === entry.version_id
                    ? t("history.restoring", { defaultValue: "Restoring" })
                    : tShell("history.restoreShort", { defaultValue: "Restore" })
                }
                onClick={() => void restoreVersion(entry)}
              />
            ) : null}
            {canEdit && isContextCommit(entry.version_status) ? (
              <HistoryActionButton
                accessibleLabel={t("history.startFromLabel", { version: entry.version_no })}
                icon={GitBranch}
                label={t("history.startFrom")}
                onClick={() => startFrom(entry)}
              />
            ) : null}
            {canEdit && entry.version_status === "draft" ? (
              <HistoryActionButton
                accessibleLabel={t("history.editDraftLabel", { version: entry.version_no })}
                icon={Edit}
                label={t("history.editDraft")}
                onClick={() => editDraft(entry)}
              />
            ) : null}
            {entry.combined_into_version_id && workspaceId ? (
              <Link className="text-button" to={`${contextPageHref(workspaceId, detail.id)}?${new URLSearchParams({
                tab: "history", [TREE_VERSION_PARAM]: entry.combined_into_version_id,
              })}`}>
                {t("versionBar.openCombinedDraft")}
              </Link>
            ) : null}
            {/* Offered whenever the parent is visible, even when it is on an
                older page not loaded yet: opening it loads that page. */}
            {priorRelation === "visible" && entry.prior_version_id ? (
              <HistoryChangesButton
                loading={diffLoadingVersionId === entry.version_id}
                onToggle={() =>
                  comparing ? closeCompareVersion() : onCompare(entry)
                }
                open={comparing}
                row={row}
              />
            ) : null}
            {/* Destructive, so last: the row pushes it to its end. */}
            {canEdit && entry.version_status === "draft" ? (
              <HistoryActionButton
                accessibleLabel={t("versionBar.discardVersion", { version: entry.version_no })}
                busy={discarding && discardVersionId === entry.version_id}
                disabled={settling(detail.id, entry.version_id)}
                icon={Trash2}
                label={t("versionBar.discard")}
                onClick={() => setDiscardVersionId(entry.version_id)}
                tone="danger"
              />
            ) : null}
          </>
        }
        author={
          <>
            <AvatarWithTimestamp
              actorType={entry.actor_type}
              name={entry.actor_display_name ?? null}
              timestamp={entry.last_saved_at ?? entry.created_at ?? null}
            />
            {reviewStatus ? (
              <span className="context-history-review">
                <span className="context-history-review-label">
                  {t("history.reviewLabel", { defaultValue: "Review" })}
                </span>
                <StatusPill status={reviewStatus} compact />
              </span>
            ) : null}
          </>
        }
        badges={
          <>
            {highlightedVersionId === entry.version_id ? (
              <span className="history-reader-visible">
                {t("history.readerVisibleVersion", {
                  defaultValue: "Readers see this version",
                })}
              </span>
            ) : null}
            <HistoryLineDelta
              added={entry.lines_added}
              removed={entry.lines_removed}
            />
          </>
        }
        description={t(presentation.descriptionKey)}
        notices={
          priorRelation === "hidden" || priorRelation === "missing" ? (
            <HistoryChangesUnavailable />
          ) : null
        }
        row={row}
        status={
          <StatusPill
            compact
            label={t(presentation.labelKey)}
            status={historyStatus}
            tone={contextHistoryPillTone(historyStatus, closedReason)}
          />
        }
      />
    );
  }

  const olderHistoryControls = (
    <>
      {historyLoadError ? (
        <StatusBanner tone="warning">{historyLoadError}</StatusBanner>
      ) : null}
      {history?.next_cursor ? (
        <div className="history-compare-toolbar">
          <button
            aria-busy={historyLoadingOlder}
            className="text-button"
            disabled={historyLoadingOlder}
            onClick={onLoadOlder}
            type="button"
          >
            {historyLoadingOlder
              ? t("history.loadingOlder", {
                  defaultValue: "Loading older versions",
                })
              : t("history.loadOlder", {
                  defaultValue: "Load older versions",
                })}
          </button>
        </div>
      ) : null}
    </>
  );
  if (versions.length === 0) {
    return (
      <>
        <div className="wiki-empty">{t("inspector.noVersionHistory")}</div>
        {olderHistoryControls}
      </>
    );
  }
  return (
    <>
      <div>
        <div className="history-help">
          {t("history.help", {
            defaultValue:
              "Versions are ordered by when they were last saved. Open draft markers are dashed. Changes shows what a version changed from its base. Compare two versions shows the differences between any pair.",
          })}
        </div>
        <div className="history-compare-toolbar">
          <button
            aria-disabled={versions.length < 2}
            className="text-button"
            disabled={versions.length < 2}
            onClick={() => {
              if (newestVersion) {
                onCompare(newestVersion);
              }
            }}
            type="button"
          >
            {tShell("history.compareTwo", {
              defaultValue: "Compare two versions",
            })}
          </button>
        </div>
        {compareStateError ? (
          <StatusBanner tone="warning">{compareStateError}</StatusBanner>
        ) : null}
        {restoreError ? (
          <StatusBanner tone="warning">{restoreError}</StatusBanner>
        ) : null}
        <HistoryGraphList
          accent="context"
          graph={historyGraph}
          renderCard={renderCard}
          rowView={(row) => {
            const highlighted = highlightedVersionId === row.entry.version_id;
            return {
              ariaCurrent:
                row.entry.version_id === visibleHeadVersionId
                  ? "page"
                  : undefined,
              className: highlighted ? "history-card-highlighted" : undefined,
              dataAttributes: {
                "data-context-version-id": row.entry.version_id,
              },
              tabIndex: highlighted ? -1 : undefined,
              tone: contextHistoryPresentation(
                row.entry.history_status ?? "state_inconsistent",
                row.entry.closed_reason,
              ).tone,
            };
          }}
        />
        {olderHistoryControls}
      </div>
      {comparedVersion && comparePair ? (
        <HistoryDiffDialog
          diff={diff}
          error={diffError}
          loading={diffLoadingVersionId === comparedVersion.version_id}
          onClose={closeCompareVersion}
          onPairChange={(pair) => onComparePair({ ...pair, origin: "history" })}
          pair={comparePair}
          publishedEndpoint={
            publishedVersion?.version_id === comparePair.from
              ? "from"
              : publishedVersion?.version_id === comparePair.to
                ? "to"
                : null
          }
          publishedVersionLabel={
            publishedVersion
              ? tShell("diff.currentPublishedVersion", {
                  version: publishedVersion.version_no,
                  defaultValue:
                    "Current published v{{version}} · visible to readers",
                })
              : undefined
          }
          versions={versionNodes}
          warning={
            crossesLineage
              ? t("history.crossLineageWarning", {
                  defaultValue:
                    "These versions are on different lineages. This diff compares snapshots across a branch, not a single progression.",
                })
              : null
          }
        />
      ) : null}
      {discardVersionId ? (
        <DiscardDraftDialog
          busy={discarding}
          confirmDisabled={settling(detail.id, discardVersionId)}
          onCancel={() => setDiscardVersionId(null)}
          onConfirm={() => void discardDraft(discardVersionId)}
        />
      ) : null}
    </>
  );
}

// Map deleted-source tombstones to the render-time marks MarkdownView swaps in
// for dangling `@cite{...}` tokens. The citation key is recomputed from the
// source's id/title/uri with the same algorithm the editor used to emit it.
function buildDeletedSourceMarks(
  tombstones: LibraryItemTombstone[],
  t: (key: string, options?: Record<string, unknown>) => string,
): Array<{ citationKey: string; label: string }> {
  const marks: Array<{ citationKey: string; label: string }> = [];
  for (const tombstone of tombstones) {
    const citationKey = citationKeyForSource({
      id: tombstone.library_item_id,
      title: tombstone.title,
      uri: tombstone.uri,
    });
    if (!citationKey) {
      continue;
    }
    const title = tombstone.title?.trim() || tombstone.uri;
    const version =
      tombstone.last_version_no != null
        ? `v${tombstone.last_version_no}`
        : null;
    const deletedAt = tombstone.deleted_at
      ? formatVersionTimestamp(tombstone.deleted_at)
      : null;
    const detail = [version, deletedAt].filter(Boolean).join(", ");
    const label = detail
      ? t("reader.deletedSource", {
          defaultValue: "{{title}} (deleted - {{detail}})",
          title,
          detail,
        })
      : t("reader.deletedSourceShort", {
          defaultValue: "{{title}} (deleted)",
          title,
        });
    marks.push({ citationKey, label });
  }
  return marks;
}

function versionBooleanField(entry: VersionEntry, field: string): boolean {
  return Reflect.get(entry as object, field) === true;
}

function versionStringField(entry: VersionEntry, field: string): string | null {
  const value = Reflect.get(entry as object, field);
  return typeof value === "string" && value.length > 0 ? value : null;
}

function ContextInspector({
  detail,
  revision,
  workspaceId,
}: {
  detail: ContextPageDetail | null;
  revision: number;
  workspaceId: string | null;
}) {
  const { t } = useTranslation("context");
  const [loadedSummary, setLoadedSummary] = useState<ContextInspectorSnapshot | null>(null);
  const [loadedBacklinks, setLoadedBacklinks] = useState<ContextInspectorSnapshot | null>(null);
  // Inspector tab state lives here (not in WorkspaceLayout) so it survives the
  // panel re-render and resets when a different page is selected.
  const [tab, setTab] = useState<ContextInspectorTab>("summary");
  useEffect(() => {
    setTab("summary");
  }, [detail?.id]);

  if (!detail) {
    return (
      <div className="inspector-empty">
        <h2>{t("inspector.emptyTitle", { defaultValue: "Context detail" })}</h2>
        <p>
          {t("inspector.emptyDescription", {
            defaultValue:
              "Select a Context page to inspect its details and citations.",
          })}
        </p>
      </div>
    );
  }

  const summary = loadedSummary?.revision === revision ? loadedSummary.data : null;
  const backlinks = loadedBacklinks?.revision === revision ? loadedBacklinks.data : null;
  return (
    <TabbedInspector
      activeKey={tab}
      ariaLabel={t("inspector.ariaLabel", { defaultValue: "Context detail" })}
      className="context-inspector"
      onActiveKeyChange={(key) => setTab(key as ContextInspectorTab)}
      tabs={[
        {
          key: "summary",
          label: t("inspector.summary", { defaultValue: "Summary" }),
          badge: summary?.warnings.length || undefined,
          content: (
            <LazyContextSummaryPanel
              detail={detail}
              revision={revision}
              workspaceId={workspaceId ?? detail.workspace_id}
              onLoaded={(data) => setLoadedSummary({ revision, data })}
            />
          ),
        },
        {
          key: "properties",
          label: t("inspector.properties", { defaultValue: "Properties" }),
          content: <ContextPropertiesPanel detail={detail} />,
        },
        {
          key: "backlinks",
          label: t("inspector.backlinks", { defaultValue: "Backlinks" }),
          badge: backlinks?.backlink_count || undefined,
          content: (
            <LazyContextBacklinksPanel
              detail={detail}
              revision={revision}
              workspaceId={workspaceId ?? detail.workspace_id}
              onLoaded={(data) => setLoadedBacklinks({ revision, data })}
            />
          ),
        },
      ]}
    />
  );
}

type ContextInspectorTab = "summary" | "properties" | "backlinks";

type ContextInspectorSnapshot = {
  revision: number;
  data: ContextPageInspector;
};

type ContextInspectorPanelProps = {
  detail: ContextPageDetail;
  revision: number;
  workspaceId: string;
  onLoaded: (data: ContextPageInspector) => void;
};

// TabbedInspector mounts only its active panel. Each activation reads a fresh
// snapshot; its page/version-scoped parent unmounts it when authority changes.
function useContextInspectorSection(
  { detail, revision, workspaceId, onLoaded }: ContextInspectorPanelProps,
  section: ContextPageInspector["section"],
) {
  const { t } = useTranslation("context");
  const result = useAsyncLoad<ContextInspectorSnapshot>(
    async (signal) => {
      const versionId = detail.version_info?.version_id;
      if (!versionId) throw new Error("Context page version unavailable.");
      const data = await readContextPageInspector(workspaceId, detail.id, versionId, section, signal);
      return { revision, data };
    },
    [workspaceId, detail.id, detail.version_info?.version_id, revision, section],
    {
      errorMessage: t(section === "summary" ? "inspector.loadError" : "neighbors.loadError"),
      signalAware: true,
      onSuccess: (snapshot) => onLoaded(snapshot.data),
    },
  );
  return {
    ...result,
    data: result.data?.revision === revision ? result.data.data : null,
  };
}

function ContextInspectorLoadState({ error, onRetry, summary = false }: {
  error: string | null;
  onRetry: () => void;
  summary?: boolean;
}) {
  const { t } = useTranslation("context");
  return error ? (
    <StatusBanner
      tone="warning"
      action={
        <button className="text-button" onClick={onRetry} type="button">
          {t("shell:actions.retry")}
        </button>
      }
    >
      {error}
    </StatusBanner>
  ) : (
    <p role="status">{t(summary ? "inspector.loadingSummary" : "neighbors.graphLoading")}</p>
  );
}

function LazyContextSummaryPanel(props: ContextInspectorPanelProps) {
  const { data, error, loading, reload } = useContextInspectorSection(props, "summary");
  if (loading || !data || error) {
    return <ContextInspectorLoadState error={loading ? null : error} onRetry={reload} summary />;
  }
  return <ContextSummaryPanel warnings={data.warnings} />;
}

function LazyContextBacklinksPanel(props: ContextInspectorPanelProps) {
  const { t } = useTranslation("context");
  const counts = useContextInspectorSection(props, "backlinks");
  const neighbors = useAsyncLoad<{ revision: number; data: GraphNeighborsPayload }>(
    async (signal) => ({
      revision: props.revision,
      data: await getContextPageNeighbors(props.workspaceId, props.detail.id, "json", signal),
    }),
    [props.workspaceId, props.detail.id, props.revision],
    { errorMessage: t("neighbors.loadError"), signalAware: true },
  );
  const retry = () => {
    counts.reload();
    neighbors.reload();
  };
  if (counts.loading || !counts.data || counts.error) {
    return <ContextInspectorLoadState error={counts.loading ? null : counts.error} onRetry={retry} />;
  }
  return (
    <ContextBacklinksPanel
      detail={props.detail}
      inspector={counts.data}
      neighbors={neighbors.data?.revision === props.revision ? neighbors.data.data : null}
      neighborsFailed={Boolean(neighbors.error)}
      neighborsLoading={neighbors.loading}
      onRetry={retry}
      workspaceId={props.workspaceId}
    />
  );
}

function ContextSummaryPanel({ warnings }: { warnings: string[] }) {
  const { t } = useTranslation("context");
  const hasWarnings = warnings.length > 0;
  return (
    <ContentSummaryPanel
      badge={
        hasWarnings
          ? warnings.length
          : t("inspector.ok", { defaultValue: "OK" })
      }
      badgeTone={hasWarnings ? "warning" : "ok"}
      description={t("inspector.warningCount", {
        count: warnings.length,
        defaultValue: "{{count}} warnings",
      })}
      heading={t("inspector.citationHealth", {
        defaultValue: "CITATION HEALTH",
      })}
      title={
        hasWarnings
          ? t("inspector.warnings", { defaultValue: "Warnings" })
          : t("inspector.noWarnings", { defaultValue: "No warnings" })
      }
      warnings={warnings}
    />
  );
}

function ContextPropertiesPanel({ detail }: { detail: ContextPageDetail }) {
  const { t } = useTranslation("context");
  const version = detail.version_info;
  const versionPresentation = version
    ? contextHistoryPresentation(version.history_status, version.closed_reason)
    : null;
  return (
    <ContentPropertiesPanel
      ariaLabel={t("inspector.contextProperties", {
        defaultValue: "Context properties",
      })}
      heading={t("inspector.properties", { defaultValue: "Properties" })}
      properties={[
        {
          label: t("inspector.type", { defaultValue: "Type" }),
          value: pageTypeLabel(detail.page_type),
        },
        {
          label: t("inspector.slug", { defaultValue: "Slug" }),
          value: detail.slug,
        },
        {
          label: t("inspector.status", { defaultValue: "Status" }),
          value: versionPresentation
            ? t(versionPresentation.labelKey)
            : humanizeEnum(detail.lifecycle_status),
        },
        {
          label: t("inspector.version", { defaultValue: "Version" }),
          value: version?.version_no
            ? `v${version.version_no}`
            : t("inspector.none", { defaultValue: "none" }),
        },
      ]}
    />
  );
}

function ContextBacklinksPanel({
  detail,
  inspector,
  neighbors,
  neighborsFailed,
  neighborsLoading,
  workspaceId,
  onRetry,
}: {
  detail: ContextPageDetail;
  inspector: ContextPageInspector;
  neighbors: GraphNeighborsPayload | null;
  neighborsFailed: boolean;
  neighborsLoading: boolean;
  workspaceId: string | null;
  onRetry: () => void;
}) {
  const { t } = useTranslation("context");
  if (neighborsLoading) {
    return (
      <p role="status">
        {t("neighbors.graphLoading", { defaultValue: "Loading graph..." })}
      </p>
    );
  }
  const backlinks = neighbors?.backlinks ?? [];
  const citations = neighbors?.citations ?? [];
  const coAccess = neighbors?.co_access ?? [];
  const outboundCount = neighbors?.outbound?.length ?? 0;
  const neighborsBounded =
    neighbors?.truncated === true || Boolean(neighbors?.warnings?.length);
  return (
    <div className="context-backlinks-sections inspector-stack">
      {neighborsFailed ? (
        <StatusBanner tone="warning" action={
          <button className="text-button" onClick={onRetry} type="button">
            {t("shell:actions.retry")}
          </button>
        }>
          {t("neighbors.loadError", {
            defaultValue:
              "Neighbor details could not be loaded. Try again later.",
          })}
        </StatusBanner>
      ) : null}
      {!neighborsFailed && neighborsBounded ? (
        <StatusBanner tone="warning">
          {t("neighbors.boundedWarning", {
            defaultValue:
              "Some relationship results were limited. The lists below may be incomplete.",
          })}
        </StatusBanner>
      ) : null}
      <ContentBacklinksPanel
        ariaLabel={t("neighbors.backlinksHeading", {
          defaultValue: "Backlinks",
        })}
        backlinks={backlinks.map((entry) => graphNeighborItem(entry, workspaceId ?? detail.workspace_id))}
        count={inspector.backlink_count ?? undefined}
        emptyLabel={
          neighborsFailed
            ? t("neighbors.unavailable", {
                defaultValue: "Neighbor list unavailable.",
              })
            : t("neighbors.emptyBacklinks", {
                defaultValue: "No visible pages link here yet.",
              })
        }
        heading={t("neighbors.backlinksHeading", { defaultValue: "BACKLINKS" })}
        metrics={[
          {
            label: t("neighbors.outbound", { defaultValue: "Outbound links" }),
            value: outboundCount,
          },
          {
            label: t("inspector.childPages", { defaultValue: "Child pages" }),
            value: inspector.children_count ?? "—",
          },
        ]}
      />
      <ContentBacklinksPanel
        ariaLabel={t("neighbors.citationsHeading", {
          defaultValue: "Citations",
        })}
        backlinks={citations.map((entry) => graphNeighborItem(entry, workspaceId ?? detail.workspace_id))}
        emptyLabel={
          neighborsFailed
            ? t("neighbors.unavailable", {
                defaultValue: "Neighbor list unavailable.",
              })
            : t("neighbors.emptyCitations", {
                defaultValue: "No visible citations yet.",
              })
        }
        heading={t("neighbors.citationsHeading", { defaultValue: "CITATIONS" })}
      />
      <ContentBacklinksPanel
        ariaLabel={t("neighbors.coAccessHeading", {
          defaultValue: "Often read together",
        })}
        backlinks={coAccess.map((entry) => graphNeighborItem(entry, workspaceId ?? detail.workspace_id))}
        emptyLabel={t("neighbors.emptyCoAccess", {
          defaultValue: "No co-access trail has been compiled yet.",
        })}
        heading={t("neighbors.coAccessHeading", {
          defaultValue: "OFTEN READ TOGETHER",
        })}
      />
    </div>
  );
}

function graphNeighborItem(
  entry: GraphNeighborEntry,
  workspaceId: string,
) {
  return {
    id: `${entry.kind}:${entry.id}:${entry.edge_kind}:${entry.direction}`,
    href:
      searchResultHref(
        {
          id: entry.id,
          type: entry.kind,
          stable_url: entry.stable_url,
          source_ref: { kind: entry.kind, id: entry.id },
        },
        workspaceId,
      ) ?? undefined,
    title: entry.title,
    meta: humanizeEnum(entry.edge_kind),
  };
}

function workspaceGraphFocusId(graphNode: GraphNode) {
  if (
    graphNode.entity_kind === "context_page" ||
    graphNode.entity_kind === "library_item"
  ) {
    return graphNode.entity_id;
  }
  if (
    graphNode.entity_kind !== "library_artifact" &&
    graphNode.entity_kind !== "library_item_version"
  ) {
    return null;
  }
  // Local Graph artifacts and versions are version-grain nodes, whereas the
  // Workspace Knowledge Map has one canonical node per Library item. Its
  // public canonical path is the safe bridge between those projections.
  const itemMatch = /^\/workspaces\/[^/]+\/library\/items\/([^/?#]+)$/u.exec(graphNode.stable_url ?? "");
  if (!itemMatch) {
    return null;
  }
  try {
    const itemId = decodeURIComponent(itemMatch[1]);
    return itemId && !itemId.includes("/") ? itemId : null;
  } catch {
    return null;
  }
}
