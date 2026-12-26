import { expect, it } from "vitest";

import type { ContextMergePreview } from "../../../shared/api/pages";
import { customMergeResolution, mergeItems, regionResult } from "../contextMerge";

it("decides a header key and a body overlap as separate places, and a key has no both", () => {
  const document = (team: string, body: string) => `---\ntype: guide\n"담당 팀": ${team}\ntitle: T\n---\n\n${body}\nend\n`;
  const ours = '"담당 팀": 플랫폼\n';
  const keepBoth = document("플랫폼", "para ours\npara theirs\n");
  const latest = document("플랫폼", "para ours\n");
  const keyStart = keepBoth.indexOf('"담당');
  const bodyStart = keepBoth.indexOf("para ours");
  const conflicts = [
    { ours, theirs: '"담당 팀": 운영\n', keep_both_start: keyStart, keep_both_end: keyStart + ours.length, latest_start: keyStart, latest_end: keyStart + ours.length },
    { ours: "para ours\n", theirs: "para theirs\n", keep_both_start: bodyStart, keep_both_end: keepBoth.indexOf("\nend"), latest_start: bodyStart, latest_end: latest.indexOf("\nend") },
  ];
  const candidate = (body: string) => ({
    body_md: body, conflict_body_md: null, block_map: [], result_hash: "a".repeat(64),
    page_metadata: { title: "T", page_type: "guide", tags: [], aliases: [], placement_parent_node_id: null },
    conflicts, offset_unit: "unicode_code_points" as const,
  });
  const preview = {
    kind: "conflict", metadata_conflicts: ["title"], latest_side: "ours",
    keep_both: candidate(keepBoth), latest: candidate(latest),
  } as unknown as ContextMergePreview;

  const [title, key, body] = mergeItems(preview);
  expect(key).toMatchObject({ part: "header", name: "담당 팀", ours, theirs: '"담당 팀": 운영\n' });
  expect(body).toMatchObject({ part: "body", startLine: 7, headings: [] });
  if (body.kind !== "region" || key.kind !== "region") throw new Error("regions expected");
  expect(regionResult(preview, key, { source: "method" }, "keep_both")).toBe(ours);
  expect(regionResult(preview, body, { source: "method" }, "keep_both")).toBe("para ours\npara theirs\n");
  // An edit keeps the line ending of the result it started from.
  expect(regionResult(preview, body, { source: "edit", value: "x\n", newline: true }, "latest")).toBe("x\n\n");

  const chosen = { [title.key]: { source: "edit" as const, value: "새 제목" }, [key.key]: { source: "theirs" as const }, [body.key]: { source: "theirs" as const } };
  expect(customMergeResolution(preview, [title, key, body], chosen, "keep_both")).toMatchObject({
    bodyMd: document("운영", "para theirs\n").replace("title: T", "title: 새 제목"),
    pageMetadata: { title: "새 제목" },
  });
  expect(customMergeResolution(preview, [title, key, body], {}, "latest")?.bodyMd).toBe(latest);
});
