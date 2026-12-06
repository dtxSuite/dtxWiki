import { useCallback, useLayoutEffect, useRef } from "react";

/**
 * Whether the screen is still on the route an action started on: the answer
 * to a request made there may move the screen (navigate, select) only while
 * it is. `routeIdentity` names the route (workspace and path, plus whatever
 * else the screen shows by); leaving the screen leaves every route.
 */
export function useStillOnRoute(routeIdentity: string) {
  const currentRef = useRef(routeIdentity);
  useLayoutEffect(() => {
    currentRef.current = routeIdentity;
    return () => {
      if (currentRef.current === routeIdentity) currentRef.current = "";
    };
  }, [routeIdentity]);
  return useCallback((origin: string) => currentRef.current === origin, []);
}
