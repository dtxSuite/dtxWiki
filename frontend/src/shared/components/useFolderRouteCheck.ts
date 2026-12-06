import { useEffect, useLayoutEffect, useRef } from "react";

import { ApiError } from "../api/client";
import { readTreeNode, type TreeNodePayload } from "../api/workspace";

/**
 * A folder route names a visible folder of this section, as the tree lists
 * them. Check once the tree is in, when the folder disappears, and on
 * Refresh. If the tree omits the folder, check the node directly.
 */
export function useFolderRouteCheck({
  workspaceId,
  section,
  folderId,
  tree,
  refreshToken,
  onNotFound,
  onError,
}: {
  workspaceId: string | null | undefined;
  section: "context" | "agent" | "library";
  /** The routed folder, or null on another route. */
  folderId: string | null;
  tree: TreeNodePayload[] | null;
  refreshToken: number;
  onNotFound: () => void;
  onError: (error: unknown) => void;
}) {
  const latest = useRef({ tree, onNotFound, onError });
  useLayoutEffect(() => {
    latest.current = { tree, onNotFound, onError };
  });
  const treeReady = tree !== null;
  const listed = tree?.some((node) => node.id === folderId) ?? false;
  useEffect(() => {
    if (!workspaceId || !folderId || !treeReady) return;
    let cancelled = false;
    const check = (folder: TreeNodePayload) => {
      if (
        !cancelled &&
        (folder.section !== section ||
          folder.node_kind !== "folder" ||
          folder.visibility_status !== "visible")
      ) {
        latest.current.onNotFound();
      }
    };
    const listed = latest.current.tree?.find((node) => node.id === folderId);
    if (listed) {
      check(listed);
    } else {
      readTreeNode(workspaceId, folderId).then(check, (exc: unknown) => {
        if (cancelled) return;
        if (exc instanceof ApiError && exc.status === 404) {
          latest.current.onNotFound();
        } else {
          latest.current.onError(exc);
        }
      });
    }
    return () => {
      cancelled = true;
    };
  }, [folderId, listed, refreshToken, section, treeReady, workspaceId]);
}
