import {
  moveTreeNode,
  reorderTreeNodeAt,
  updateTreeNode,
  type TreeNodePayload,
} from "../api/workspace";
import type { TreeScreenRead } from "./useTreeScreenData";

export type TreeRailFailure = "move" | "reorder";

/**
 * What a tree edit changed beyond the tree itself. A move reveals the path
 * above the moved node, read from the server's answer so it holds even when
 * another actor moved the destination meanwhile. Renaming a node whose
 * target the server renames with it renames that target in the section's
 * list and, when open, in its view too: both are read again.
 */
export type TreeEditRefresh = Pick<TreeScreenRead, "reveal" | "list" | "openTarget">;

// The targets the server renames with their node (backend
// TreeService.update_node); a Library item keeps its own title.
const RENAMED_WITH_NODE = new Set(["context_page", "agent_page", "ask_session"]);

/**
 * Snapshot the nodes and overview targets removed by a delete. A refresh
 * can remove the nodes from the tree before the delete response arrives.
 */
export function deletedSubtree(
  nodes: TreeNodePayload[],
  rootNodeId: string,
  listTargetKind: string,
) {
  const nodeIds = new Set([rootNodeId]);
  let changed = true;
  while (changed) {
    changed = false;
    for (const node of nodes) {
      if (node.parent_id && nodeIds.has(node.parent_id) && !nodeIds.has(node.id)) {
        nodeIds.add(node.id);
        changed = true;
      }
    }
  }
  const targetIds = new Set(
    nodes.flatMap((node) =>
      nodeIds.has(node.id) && node.target_kind === listTargetKind && node.target_id
        ? [node.target_id]
        : [],
    ),
  );
  return { nodeIds, targetIds };
}

/**
 * The tree edits every TreeRail screen offers: rename, the Move dialog, and
 * the rail's drag and drop and Move up/down.
 *
 * A tree edit only changes the tree: the screen refreshes the tree and keeps
 * what it shows. `refresh` therefore receives no node to select, only what
 * else the edit changed.
 */
export function treeNodeActions({
  workspaceId,
  dropReason,
  failureMessages,
  clearError,
  showError,
  refresh,
}: {
  workspaceId: string | null | undefined;
  /** Audit reason recorded for a drag-and-drop move. */
  dropReason: string;
  /** Banner fallback for a failed rail action. */
  failureMessages: Record<TreeRailFailure, string>;
  clearError: () => void;
  showError: (error: unknown, fallback: string) => void;
  refresh: (change: TreeEditRefresh) => Promise<void> | void;
}) {
  async function write(
    request: (workspaceId: string) => Promise<TreeNodePayload>,
    change: (node: TreeNodePayload) => TreeEditRefresh,
  ) {
    if (!workspaceId) {
      return;
    }
    clearError();
    await refresh(change(await request(workspaceId)));
  }

  // Dialog actions let failures reach the dialog, which stays open. Rail
  // actions report them in the screen's banner and rethrow, so the rail's live
  // region announces a failed move rather than a landing.
  async function reported(failure: TreeRailFailure, action: () => Promise<void>) {
    try {
      await action();
    } catch (exc) {
      showError(exc, failureMessages[failure]);
      throw exc;
    }
  }

  function rename(node: TreeNodePayload, displayName: string) {
    return write(
      (id) => updateTreeNode(id, node.id, { display_name: displayName }),
      (renamed) => {
        const target =
          renamed.target_kind !== null && RENAMED_WITH_NODE.has(renamed.target_kind)
            ? renamed.target_id
            : null;
        return { list: target !== null, openTarget: target };
      },
    );
  }

  function moveToParent(node: TreeNodePayload, newParentId: string, reason: string) {
    return write(
      (id) =>
        moveTreeNode(id, {
          new_parent_id: newParentId,
          node_id: node.id,
          ...(reason.trim() ? { reason: reason.trim() } : {}),
        }),
      (moved) => ({
        reveal: moved.breadcrumb
          .map((entry) => entry.id)
          .filter((nodeId) => nodeId !== moved.id),
      }),
    );
  }

  function moveByDrop(node: TreeNodePayload, newParentNode: TreeNodePayload) {
    return reported("move", () => moveToParent(node, newParentNode.id, dropReason));
  }

  // The anchor row was visible when the node was dropped beside it, so the
  // folders above the landing place are open already. Expanding nothing also
  // keeps any folder the actor collapsed while the request was pending.
  function reorderToAnchor(
    node: TreeNodePayload,
    anchorNode: TreeNodePayload,
    placement: "before" | "after",
  ) {
    return reported("reorder", () =>
      write(
        (id) => reorderTreeNodeAt(id, node.id, anchorNode.id, placement),
        () => ({}),
      ),
    );
  }

  return { rename, moveToParent, moveByDrop, reorderToAnchor };
}
