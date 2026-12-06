import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import {
  listTreeData,
  type TreeNodePayload,
  type TreeSectionPolicy,
} from "../api/workspace";
import { nextExpandedNodeIds } from "./treeRouteState";

/** One page of a TreeRail screen's list, whatever its endpoint returns. */
export type TreeScreenPage<Item> = {
  items: Item[];
  nextCursor: string | null;
  /** Rows the list query matches, or null when the endpoint does not count. */
  total: number | null;
};

export type TreeScreenRead = {
  /** Re-read the tree (default true). */
  tree?: boolean;
  /** Re-read the list's first page. */
  list?: boolean;
  /** Re-read what the screen shows from its own load (`readRouteData`). */
  routeData?: boolean;
  /** Folders to open once the tree answers, so a moved node stays in view. */
  reveal?: Array<string | null>;
  /** Return a failure instead of reporting it through `onError`. */
  quiet?: boolean;
  /** A page or item renamed: read it again too if the screen has it open. */
  openTarget?: string | null;
};

export type TreeScreenReadResult = {
  /** The tree the server answered, shown or not: for finding a node in it. */
  tree: TreeNodePayload[] | null;
  /** A failure no later read of the same part is on its way to replace. */
  error: unknown;
};

export type TreeScreenStatus = "loading" | "ready" | "failed";

type TreeSnapshot = {
  nodes: TreeNodePayload[];
  policies: Record<string, TreeSectionPolicy>;
};

type ListSnapshot<Item> = {
  /** The query the rows answer. */
  scope: string;
  /** Changes whenever the rows are replaced; Load more appends only to its own. */
  revision: number;
  rows: Item[];
  cursor: string | null;
  total: number | null;
};

type ScreenData<Item> = {
  treeScope: string;
  listScope: string;
  tree: TreeSnapshot | null;
  list: ListSnapshot<Item> | null;
  treeFailed: boolean;
  listFailed: boolean;
  /** The workspace's first route-data read has answered, or failed. */
  routeSettled: boolean;
  loadingMore: boolean;
};

/**
 * The tree and list of a TreeRail screen (Context, Agent, Library), owned in
 * one place. Every read of them goes through here, the screen's first load,
 * the refresh after a change, the rail's Refresh and Load more alike, and only
 * this hook puts an answer on screen. One order holds for all of them:
 *
 * - Reads and the screen's own changes (`removeLocally`, `addLocally`) take a
 *   number in one sequence. For the tree and the list each, what is shown
 *   only moves forward: an answer is shown only when nothing later has been
 *   shown, and a change made on screen counts as shown. An answer to a read
 *   that started before a change therefore never puts back what the change
 *   removed; the next read brings whatever else it carried.
 * - A failure is reported only when no later read of that part has started:
 *   that read reports its own outcome.
 * - Answers belong to the workspace, and the list's to its query
 *   (`listKey`), not to the route: the screen may navigate meanwhile. While a
 *   new query's first page is on its way the rows of the previous one stay,
 *   without Load more or a count; if that read fails they go.
 * - What a render hands out to change or re-read the screen acts only while
 *   the screen still shows that render's workspace: a write that completes
 *   after the workspace changed changes nothing on screen.
 * - The rail's Refresh reads again everything the screen shows from the
 *   server: the tree, the list, what the screen loads itself
 *   (`readRouteData`) and its open page or item. The screen's route data is
 *   a part like the tree and the list, ordered and reported the same way.
 * - The open page or item is read again on `openTargetToken`: the rail's
 *   Refresh, an explicit selection, a rename of that page or item. The
 *   screen shows such a read only if its detail did not change meanwhile.
 */
export function useTreeScreenData<Item extends { id: string }>({
  section,
  workspaceId,
  listKey,
  listTargetKind,
  routeTargetId,
  readRouteData,
  fetchPage,
  updateExpandedNodeIds,
  onError,
}: {
  section: "context" | "agent" | "library";
  workspaceId: string | null | undefined;
  /** The list query (filter, page size). */
  listKey: string;
  /** The `target_kind` of tree nodes whose targets are the list's rows. */
  listTargetKind: string;
  /** What the route opens: a page or item id, or a node id of the tree. */
  routeTargetId: string | null;
  /**
   * Reads again what the screen shows from its own load (not the open page
   * or item, which `openTargetToken` reads), and returns how to show it:
   * shown only if no later read of it was shown, in the same workspace.
   */
  readRouteData?: (
    workspaceId: string,
    read: { first: boolean },
  ) => Promise<(() => void) | void>;
  fetchPage: (workspaceId: string, cursor: string | null) => Promise<TreeScreenPage<Item>>;
  updateExpandedNodeIds: (update: (current: string[]) => string[]) => void;
  /** A failed read: the first load, a refresh or Load more. */
  onError: (error: unknown, read: "load" | "refresh" | "loadMore") => void;
}) {
  const treeScope = workspaceId ? `${workspaceId}:${section}` : "";
  const listScope = `${treeScope}:${listKey}`;
  const [data, setData] = useState<ScreenData<Item>>(() => emptyData(treeScope, listScope));
  // Handlers decide from what was last committed, not from their render.
  const dataRef = useRef(data);
  const seqRef = useRef(0);
  const shownTreeRef = useRef(0);
  const shownListRef = useRef(0);
  const askedTreeRef = useRef(0);
  const askedListRef = useRef(0);
  const shownRouteRef = useRef(0);
  const askedRouteRef = useRef(0);
  const revisionRef = useRef(0);
  // Pages and items this screen removed in the workspace: deleted, or found
  // unavailable.
  const removedTargetsRef = useRef(new Set<string>());
  // The rail Refresh running, and the tree scope (workspace) it runs in.
  const refreshRunRef = useRef(0);
  const [refreshRun, setRefreshRun] = useState<{ run: number; scope: string } | null>(null);
  const refreshing = Boolean(treeScope) && refreshRun?.scope === treeScope;
  const [openTargetToken, setOpenTargetToken] = useState(0);
  const reloadOpenTarget = useCallback(() => setOpenTargetToken((token) => token + 1), []);
  // The latest render's screen: a read asked from an older render reads the
  // screen's current workspace and query, and reports through it.
  const latest = useRef({ workspaceId, treeScope, listScope, routeTargetId, readRouteData, fetchPage, updateExpandedNodeIds, onError });
  useLayoutEffect(() => {
    latest.current = { workspaceId, treeScope, listScope, routeTargetId, readRouteData, fetchPage, updateExpandedNodeIds, onError };
  });

  const commit = useCallback((update: (current: ScreenData<Item>) => ScreenData<Item>) => {
    dataRef.current = update(dataRef.current);
    setData(dataRef.current);
  }, []);

  useEffect(() => {
    removedTargetsRef.current = new Set();
    commit((current) => ({ ...current, treeScope, tree: null, treeFailed: false, routeSettled: false }));
    if (treeScope) void read({ tree: true, routeData: true, first: true });
    // A new workspace starts its own tree; `read` keeps the scope it starts in.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [treeScope]);

  useEffect(() => {
    commit((current) => ({
      ...current,
      listScope,
      // Another query's rows stay until this one's first page answers; a
      // Load more still on its way belongs to the query left.
      list: current.list?.scope.startsWith(`${treeScope}:`)
        ? { ...current.list, revision: ++revisionRef.current }
        : null,
      listFailed: false,
      loadingMore: false,
    }));
    if (treeScope) void read({ tree: false, list: true, first: true });
    // A new list query starts its own list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listScope]);

  /**
   * Reads the tree and/or the list's first page. Never rejects: a failure is
   * reported through `onError` (or returned when `quiet`) unless a later read
   * of that part is on its way.
   */
  // Whether the route opens this page or item, by its id or by its node.
  const opensTarget = useCallback((targetId: string) => {
    const routed = latest.current.routeTargetId;
    return (
      routed !== null &&
      (routed === targetId ||
        (dataRef.current.tree?.nodes.some((node) => node.id === routed && node.target_id === targetId) ?? false))
    );
  }, []);

  const read = useCallback(async ({
    tree = true,
    list = false,
    routeData = false,
    reveal = [],
    quiet = false,
    openTarget = null,
    first = false,
  }: TreeScreenRead & { first?: boolean } = {}): Promise<TreeScreenReadResult> => {
    const { workspaceId: id, treeScope: treeAsked, listScope: listAsked } = latest.current;
    if (!id) return { tree: null, error: null };
    if (openTarget && opensTarget(openTarget)) reloadOpenTarget();
    const seq = ++seqRef.current;
    if (tree) askedTreeRef.current = seq;
    if (list) askedListRef.current = seq;
    if (routeData) askedRouteRef.current = seq;
    // Every part reports its own failure; a quiet read returns the first.
    let error: unknown = null;
    const fail = (reason: unknown) => {
      if (error === null) error = reason;
      if (!quiet) latest.current.onError(reason, first ? "load" : "refresh");
    };
    // Each part is shown as soon as it answers: a slow part holds no other.
    const readTree = async (): Promise<TreeNodePayload[] | null> => {
      if (!tree) return null;
      let answer: TreeSnapshot;
      try {
        answer = await listTreeData(id, section);
      } catch (reason) {
        if (treeAsked !== dataRef.current.treeScope) return null;
        if (seq === askedTreeRef.current) {
          commit((current) => (current.tree ? current : { ...current, treeFailed: true }));
          fail(reason);
        }
        if (reveal.length > 0) {
          latest.current.updateExpandedNodeIds((current) =>
            nextExpandedNodeIds(current, { revealIds: reveal }),
          );
        }
        return null;
      }
      if (treeAsked !== dataRef.current.treeScope) return answer.nodes;
      let shownNodes: TreeNodePayload[] | undefined;
      if (seq > shownTreeRef.current) {
        shownTreeRef.current = seq;
        shownNodes = answer.nodes;
        commit((current) => ({
          ...current,
          tree: { nodes: answer.nodes, policies: answer.policies },
          treeFailed: false,
        }));
      }
      if (shownNodes || reveal.length > 0) {
        latest.current.updateExpandedNodeIds((current) =>
          nextExpandedNodeIds(current, { nodes: shownNodes, revealIds: reveal }),
        );
      }
      return answer.nodes;
    };
    const readList = async () => {
      if (!list) return;
      let page: TreeScreenPage<Item>;
      try {
        page = await latest.current.fetchPage(id, null);
      } catch (reason) {
        if (listAsked === dataRef.current.listScope && seq === askedListRef.current) {
          // The rows on screen stay for their own query, not for another one.
          commit((current) =>
            current.list?.scope === listAsked
              ? current
              : { ...current, list: null, listFailed: true },
          );
          fail(reason);
        }
        return;
      }
      if (listAsked !== dataRef.current.listScope || seq <= shownListRef.current) return;
      shownListRef.current = seq;
      commit((current) => ({
        ...current,
        // Every first page shown starts a new tail, even with the same cursor.
        list: {
          scope: listAsked,
          revision: ++revisionRef.current,
          rows: page.items,
          cursor: page.nextCursor,
          total: page.total,
        },
        listFailed: false,
        loadingMore: false,
      }));
    };
    const readRoute = async () => {
      if (!routeData) return;
      // The first paint waits until route data is shown, or the latest read
      // of it has answered: a superseded read settles nothing.
      const settle = () => {
        if (treeAsked === dataRef.current.treeScope && !dataRef.current.routeSettled) {
          commit((current) => ({ ...current, routeSettled: true }));
        }
      };
      const readRouteData = latest.current.readRouteData;
      let show: (() => void) | void = undefined;
      try {
        if (readRouteData) show = await readRouteData(id, { first });
      } catch (reason) {
        if (treeAsked === dataRef.current.treeScope && seq === askedRouteRef.current) {
          fail(reason);
          settle();
        }
        return;
      }
      if (treeAsked !== dataRef.current.treeScope) return;
      // Nothing to show (an optional read that failed) leaves what is shown,
      // and an earlier read still on its way may show its answer.
      if (show && seq > shownRouteRef.current) {
        shownRouteRef.current = seq;
        show();
        settle();
      } else if (seq === askedRouteRef.current) {
        settle();
      }
    };
    const [treeNodes] = await Promise.all([readTree(), readList(), readRoute()]);
    return { tree: treeNodes, error };
  }, [commit, opensTarget, reloadOpenTarget, section]);

  // The rail's Refresh button: everything the screen shows from the server.
  async function refreshFromRail() {
    if (refreshing) return;
    const run = ++refreshRunRef.current;
    setRefreshRun({ run, scope: latest.current.treeScope });
    reloadOpenTarget();
    try {
      await read({ tree: true, list: true, routeData: true });
    } finally {
      setRefreshRun((current) => (current?.run === run ? null : current));
    }
  }

  async function loadMore() {
    const id = latest.current.workspaceId;
    const shown = dataRef.current.list;
    const scope = dataRef.current.listScope;
    if (!id || !shown || shown.scope !== scope || shown.cursor === null || dataRef.current.loadingMore) {
      return;
    }
    const { revision, cursor } = shown;
    // Load more appends only to the rows it was asked from.
    const belongs = () =>
      dataRef.current.listScope === scope && dataRef.current.list?.revision === revision;
    commit((current) => ({ ...current, loadingMore: true }));
    try {
      const page = await latest.current.fetchPage(id, cursor);
      if (belongs()) {
        commit((current) =>
          current.list
            ? {
                ...current,
                list: {
                  ...current.list,
                  rows: dedupe([...current.list.rows, ...page.items]),
                  cursor: page.nextCursor,
                },
              }
            : current,
        );
      }
    } catch (exc) {
      if (belongs()) latest.current.onError(exc, "loadMore");
    } finally {
      if (belongs()) commit((current) => ({ ...current, loadingMore: false }));
    }
  }

  /**
   * A change on screen to these parts counts as shown: no answer to a read
   * started before it is shown. A part with such a read on its way, or not
   * on screen yet, is read again; that read starts after the change.
   */
  const claim = useCallback(({ tree, list }: { tree: boolean; list: boolean }) => {
    const seq = ++seqRef.current;
    const again = {
      tree: tree && (!dataRef.current.tree || askedTreeRef.current > shownTreeRef.current),
      list: list && (!dataRef.current.list || askedListRef.current > shownListRef.current),
    };
    if (tree) shownTreeRef.current = seq;
    if (list) shownListRef.current = seq;
    return again;
  }, []);

  /**
   * The screen removed these nodes with everything below them (a delete), or
   * the rows and nodes of these pages or items (found unavailable). It shows
   * the change now, and no answer to a read started before it is shown. The
   * count drops by the removed rows it listed; when the change may reach
   * rows not loaded yet, the count is unknown until the list is re-read.
   * Stable across renders, like the other local changes, for effects.
   */
  const removeLocally = useCallback(
    ({ nodeIds = [], targetIds = [] }: { nodeIds?: Iterable<string>; targetIds?: Iterable<string> }) => {
      const again = claim({ tree: true, list: true });
      const shownNodes = dataRef.current.tree?.nodes ?? [];
      const nodes = subtree(shownNodes, new Set(nodeIds));
      const targets = new Set(targetIds);
      for (const node of shownNodes) {
        if (node.target_id === null) continue;
        if (targets.has(node.target_id)) nodes.add(node.id);
        else if (nodes.has(node.id) && node.target_kind === listTargetKind) targets.add(node.target_id);
      }
      for (const targetId of targets) removedTargetsRef.current.add(targetId);
      commit((current) => {
        const tree = current.tree
          ? { ...current.tree, nodes: current.tree.nodes.filter((node) => !nodes.has(node.id)) }
          : null;
        if (!current.list) return { ...current, tree };
        const rows = current.list.rows.filter((item) => !targets.has(item.id));
        const listed = current.list.rows.length - rows.length;
        const total =
          current.list.total === null || (listed < targets.size && current.list.cursor !== null)
            ? null
            : Math.max(0, current.list.total - listed);
        return {
          ...current,
          tree,
          // A Load more on its way was asked before the change.
          list: { ...current.list, rows, total, revision: ++revisionRef.current },
          loadingMore: false,
        };
      });
      if (again.tree || again.list) void read(again);
    },
    [claim, commit, listTargetKind, read],
  );

  /** A node the screen created (a folder), shown at once. */
  const addLocally = useCallback(
    (node: TreeNodePayload) => {
      const again = claim({ tree: true, list: false });
      if (again.tree) void read(again);
      commit((current) =>
        current.tree && !current.tree.nodes.some((shown) => shown.id === node.id)
          ? { ...current, tree: { ...current.tree, nodes: [...current.tree.nodes, node] } }
          : current,
      );
    },
    [claim, commit, read],
  );

  /** Whether the tree or the list on screen shows this page or item. */
  const lists = useCallback(
    (targetId: string) =>
      (dataRef.current.tree?.nodes.some((node) => node.target_id === targetId) ?? false) ||
      (dataRef.current.list?.rows.some((item) => item.id === targetId) ?? false),
    [],
  );

  /** Whether this screen removed the page or item. */
  const wasRemoved = useCallback(
    (targetId: string) => removedTargetsRef.current.has(targetId),
    [],
  );

  /**
   * Updates rows already listed from a detail read newer than them: a change
   * on screen like the others.
   */
  const patchItems = useCallback(
    (update: (items: Item[]) => Item[]) => {
      const shown = dataRef.current.list;
      if (!shown) return;
      const rows = update(shown.rows);
      if (rows === shown.rows) return;
      const again = claim({ tree: false, list: true });
      commit((current) => (current.list ? { ...current, list: { ...current.list, rows } } : current));
      if (again.list) void read(again);
    },
    [claim, commit, read],
  );

  // What the render can show: this workspace's tree, and its rows, of this
  // query or, until it answers, of the previous one.
  const sameTree = data.treeScope === treeScope;
  const treeShown = sameTree ? data.tree : null;
  const listShown = sameTree && data.list?.scope.startsWith(`${treeScope}:`) ? data.list : null;
  const listCurrent = listShown !== null && listShown.scope === listScope;
  const listFailed = sameTree && data.listScope === listScope && data.listFailed;
  const treeFailed = sameTree && data.treeFailed;
  const routeSettled = sameTree && data.routeSettled;
  const status = useMemo(
    () => ({
      tree: (treeShown ? "ready" : treeFailed ? "failed" : "loading") as TreeScreenStatus,
      list: (listCurrent ? "ready" : listFailed ? "failed" : "loading") as TreeScreenStatus,
      /** Whether the workspace's first route-data read has answered or failed. */
      routeData: routeSettled,
    }),
    [listCurrent, listFailed, routeSettled, treeFailed, treeShown],
  );

  // This render's workspace: what it hands out acts only while the screen
  // shows it.
  const scoped = useMemo(() => {
    const own = () => latest.current.workspaceId === workspaceId;
    return {
      read: (request?: TreeScreenRead) =>
        own() ? read(request) : Promise.resolve<TreeScreenReadResult>({ tree: null, error: null }),
      removeLocally: (change: Parameters<typeof removeLocally>[0]) => {
        if (own()) removeLocally(change);
      },
      addLocally: (node: TreeNodePayload) => {
        if (own()) addLocally(node);
      },
      patchItems: (update: (items: Item[]) => Item[]) => {
        if (own()) patchItems(update);
      },
      reloadOpenTarget: () => {
        if (own()) reloadOpenTarget();
      },
    };
  }, [addLocally, patchItems, read, reloadOpenTarget, removeLocally, workspaceId]);

  return {
    /** Null until a tree is shown. */
    tree: treeShown?.nodes ?? null,
    policies: treeShown?.policies ?? NO_POLICIES,
    /** Null until the list has rows to show. */
    items: listShown?.rows ?? null,
    total: listCurrent ? listShown.total : null,
    hasMore: listCurrent && listShown.cursor !== null,
    status,
    loadingMore: sameTree && data.loadingMore,
    refreshing,
    refreshFromRail,
    loadMore,
    lists,
    wasRemoved,
    openTargetToken,
    ...scoped,
  };
}

const NO_POLICIES: Record<string, TreeSectionPolicy> = {};

function emptyData<Item>(treeScope: string, listScope: string): ScreenData<Item> {
  return {
    treeScope,
    listScope,
    tree: null,
    list: null,
    treeFailed: false,
    listFailed: false,
    routeSettled: false,
    loadingMore: false,
  };
}

// These nodes and everything below them.
function subtree(nodes: TreeNodePayload[], roots: Set<string>) {
  const below = new Set(roots);
  let grew = below.size > 0;
  while (grew) {
    grew = false;
    for (const node of nodes) {
      if (node.parent_id && below.has(node.parent_id) && !below.has(node.id)) {
        below.add(node.id);
        grew = true;
      }
    }
  }
  return below;
}

function dedupe<Item extends { id: string }>(items: Item[]): Item[] {
  const seen = new Set<string>();
  return items.filter((item) => {
    if (seen.has(item.id)) return false;
    seen.add(item.id);
    return true;
  });
}
