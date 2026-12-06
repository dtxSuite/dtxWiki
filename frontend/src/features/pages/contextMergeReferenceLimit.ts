import type { TFunction } from "i18next";

import { apiErrorMessage } from "../../shared/api/client";
import { ContextMergeReferenceLimitError, type ContextMergePreview } from "../../shared/api/pages";

export { ContextMergeReferenceLimitError };

type ReferenceLimit = NonNullable<ContextMergePreview["reference_limit"]>;

export function formatContextMergeReferenceLimit(t: TFunction<"context">, { count, limit }: ReferenceLimit): string {
  return t("merge.referenceLimit", { count, limit, excess: count - limit });
}

export function localizedContextMergeReferenceLimit(t: TFunction<"context">, referenceLimit: ReferenceLimit) {
  return new ContextMergeReferenceLimitError(referenceLimit, formatContextMergeReferenceLimit(t, referenceLimit));
}

/** apiErrorMessage that also shows this module's localized limit refusal. */
export function mergeErrorMessage(error: unknown, fallback: string): string {
  return error instanceof ContextMergeReferenceLimitError ? error.message : apiErrorMessage(error, fallback);
}
