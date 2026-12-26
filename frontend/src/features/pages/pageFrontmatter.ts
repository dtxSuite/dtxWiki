import { isAlias, isCollection, isMap, isScalar, isSeq, Lexer, parseDocument, visit, type Node } from "yaml";

/**
 * The YAML header of a page: where it is, what it says and one edit of it.
 *
 * The header is the author's text and the one place its values live. An edit
 * writes the named keys anew and leaves the lines of every other key, all
 * comments and the key order alone; a header in an unusual form first gets one
 * key per line. The rules match `frontmatter_header.py`, and `header_edits.json`
 * holds both to the same results; the server decides what is stored.
 */

/** Any one-line text; the author's own word for the kind of document. */
export type PageType = string;

export const DEFAULT_PAGE_TYPE = "document";
export const PAGE_TYPE_MAX_LENGTH = 256;
export const DESCRIPTION_KEY = "description";

/**
 * Header keys that are not listed as further properties: those with an input
 * of their own, and the two that dtxWiki used to write into every page.
 */
const FIELD_KEYS = ["title", "type", "tags", "aliases", DESCRIPTION_KEY, "slug", "icon"];

export type PageMetadata = {
  type: PageType;
  tags: string[];
  aliases: string[];
};

export type ParsedPageDocument = {
  body: string;
  /** The 1-based source line `body` starts on (1 when nothing was stripped). */
  bodyStartLine: number;
  /** Everything before `body`, exactly as written; "" without a header. */
  header: string;
  metadata: PageMetadata;
};

/** A value as its author spelled it: `1.10` stays "1.10". */
export type HeaderDisplay = string | { items: HeaderDisplay[] } | { fields: Array<[string, HeaderDisplay]> };

export type HeaderEntry = {
  key: string;
  /**
   * What stands before the colon in plain form: `key`, or `? key` and a new
   * line for a key that is a list or too long for one line.
   */
  name: string;
  value: unknown;
  display: HeaderDisplay;
  /** The characters of a scalar value; null for a list or a mapping. */
  text: string | null;
  /** The entries of a list value; null when the value is not a list. */
  items: Array<{ text: string | null; start: number; end: number; own: boolean }> | null;
  block: boolean;
  start: number;
  /** Just after the colon that ends the key. */
  keyEnd: number;
  valueStart: number;
  valueEnd: number;
};

export type HeaderProblem = { line: number; duplicate: string | null };

export type PageHeader = {
  entries: HeaderEntry[];
  problem: HeaderProblem | null;
  /** Written as one `{key: value}` mapping instead of one key per line. */
  flow: boolean;
};

export type HeaderValue = string | string[];

const KEY_LINE = /^(?:(?:(?:"[^"]*"|'[^']*')[ \t]*|[^\s#\-?>|*&!%@`[\]{}"',].*?):(?:\s|$)|\{)/;
/** `key: |` or `- >-`: the deeper lines below are text, whatever they say. */
const BLOCK_SCALAR = /[:-][ \t]+(?:[&!]\S*[ \t]+){0,2}[|>][-+0-9]{0,2}(?:[ \t]+#.*)?$/;
/** YAML takes no longer key in front of a colon. */
const MAX_KEY = 1000;
const PLAIN = /^\p{L}(?:[\p{L}\p{N}_ /.-]*[\p{L}\p{N}_/.-])?$/u;
const RESERVED = new Set(["true", "false", "null", "yes", "no", "on", "off", "y", "n"]);
const EMPTY_HEADER: PageHeader = { entries: [], problem: null, flow: false };

function isDelimiter(line: string) {
  return /^(?:---|\.\.\.)[ \t\r]*$/.test(line);
}

function indentOf(line: string) {
  return line.length - line.trimStart().length;
}

/** Offsets of the header text and of the text after its closing line. */
function headerSpan(markdown: string): [start: number, end: number, body: number] | null {
  const start = markdown.indexOf("\n") + 1;
  if (start === 0 || markdown.slice(0, start).trim() !== "---") return null;
  let hasKey = false;
  let hasContent = false;
  // The indentation of the line that opened a block scalar.
  let scalar: number | null = null;
  for (let at = start; at <= markdown.length;) {
    const newline = markdown.indexOf("\n", at);
    const next = newline < 0 ? markdown.length : newline + 1;
    const line = markdown.slice(at, newline < 0 ? markdown.length : newline);
    const text = line.trim();
    if (text && (scalar === null || indentOf(line) <= scalar)) {
      scalar = null;
      if (text === "---" || text === "...") return hasKey ? [start, at, next] : null;
      if (!text.startsWith("#")) {
        if (BLOCK_SCALAR.test(text)) scalar = indentOf(line);
        // A mapping may be indented as a whole, which its first line shows.
        hasKey ||= KEY_LINE.test(hasContent ? line : text);
        hasContent = true;
      }
    }
    if (newline < 0) return null;
    at = next;
  }
  return null;
}

/** The YAML between the delimiters of a header taken from `parsePageDocument`. */
export function headerText(header: string): string {
  const span = headerSpan(header);
  return span ? header.slice(span[0], span[1]) : "";
}

/** A header holding this YAML. Pasted delimiter lines are not part of it. */
export function headerWithText(text: string): string {
  const lines = text.replace(/\r\n?/g, "\n").replace(/^\uFEFF/, "").split("\n").filter((line) => !isDelimiter(line));
  const yaml = lines.join("\n");
  return yaml.trim() ? `---\n${yaml}\n---\n` : "";
}

export function readHeader(text: string): PageHeader {
  if (!text.trim()) return EMPTY_HEADER;
  const lineAt = (offset: number) => text.slice(0, offset).split("\n").length;
  const failed = (offset: number, duplicate: string | null = null): PageHeader =>
    ({ entries: [], problem: { line: lineAt(offset), duplicate }, flow: false });
  const document = parseDocument(text, { version: "1.2", schema: "core", merge: false, prettyErrors: false, keepSourceTokens: true, logLevel: "silent" });
  const error = document.errors[0];
  if (error) {
    const duplicate = error.code === "DUPLICATE_KEY" ? /^[^:\n]*/.exec(text.slice(error.pos[0]))?.[0].trim() ?? null : null;
    // A bracket or quote left open is noticed later than it is written: name the key it is under.
    const open = /^Flow |closing/.test(error.message) && isMap(document.contents)
      ? document.contents.items.map((pair) => (pair.key as Node | null)?.range?.[0] ?? 0).filter((start) => start < error.pos[0]).pop()
      : undefined;
    return failed(open ?? error.pos[0], duplicate);
  }
  const root = document.contents;
  if (!isMap(root)) return failed(0);
  // 1 and "1" are one name wherever these values are read as JSON.
  let repeated: Node | null = null;
  visit(document, { Map: (_, map) => {
    const names = map.items.map((pair) => isScalar(pair.key) ? scalarText(pair.key) : null);
    const index = names.findIndex((name, at) => name !== null && names.indexOf(name) < at);
    if (index >= 0) repeated ??= map.items[index].key as Node;
  } });
  if (repeated) return failed((repeated as Node).range?.[0] ?? 0, scalarText(repeated));
  let values: Map<unknown, unknown>;
  try {
    values = document.toJS({ mapAsMap: true }) as Map<unknown, unknown>;
    JSON.stringify(document.toJS());
  } catch {
    return failed(0);
  }
  const jsValues = [...values.values()];
  const entries = root.items.map((pair, index): HeaderEntry => {
    const key = pair.key as Node;
    const [scalarStart, keyEnd] = key.range ?? [0, 0];
    const marked = (token: { type: string }) => token.type === "anchor" || token.type === "tag";
    const keyStart = pair.srcToken?.start.find(marked)?.offset ?? scalarStart;
    const node = pair.value as Node | null;
    const [from, to] = node?.range ?? [keyEnd, keyEnd];
    // An anchor or a tag belongs to the value but not to its range.
    const marks = pair.srcToken?.sep ?? [];
    const colon = marks.find((token) => token.type === "map-value-ind")?.offset ?? -1;
    const valueAt = marks.find(marked)?.offset ?? from;
    // An empty value stands right after its colon, before any comment.
    const empty = from === to && valueAt === from;
    const start = empty ? (colon < 0 ? keyEnd : colon + 1) : valueAt;
    const block = isCollection(node) ? !node.flow : false;
    const trimmed = block || (isScalar(node) && node.type?.startsWith("BLOCK"));
    const end = empty ? start : trimmed ? start + text.slice(start, to).trimEnd().length : to;
    const resolved = (item: unknown) => isAlias(item) ? item.resolve(document) : item;
    const displayOf = (item: unknown): HeaderDisplay => {
      const at = resolved(item);
      if (isSeq(at)) return { items: at.items.map(displayOf) };
      if (isMap(at)) return { fields: at.items.map((field) => [String(displayOf(field.key)), displayOf(field.value)]) };
      return isScalar(at) ? scalarText(at) : "";
    };
    const target = resolved(node);
    return {
      key: isScalar(key) ? scalarText(key) : text.slice(keyStart, keyEnd),
      name: keyName(text.slice(keyStart, keyEnd), isScalar(key) ? scalarText(key) : null),
      value: plainValue(jsValues[index]),
      display: displayOf(target),
      text: isScalar(target) ? scalarText(target) : null,
      items: isSeq(target)
        ? target.items.map((item) => {
          const child = item as Node;
          const scalar = resolved(child);
          const [first, last] = child.range ?? [0, 0];
          // A tag, an anchor or a second line belongs to the old place.
          const own = isAlias(child) || (isScalar(child) && !child.tag && !child.anchor && !text.slice(first, last).includes("\n"));
          return { text: isScalar(scalar) ? scalarText(scalar) : null, start: first, end: last, own };
        })
        : null,
      block,
      start: keyStart,
      keyEnd: colon < 0 ? keyEnd : colon + 1,
      valueStart: start,
      valueEnd: end,
    };
  });
  return { entries, problem: null, flow: Boolean(root.flow) };
}

function keyName(written: string, text: string | null): string {
  written ||= "\"\"";
  // An anchor or a tag has to stay on its key.
  const name = written.includes("\n") && text !== null && !/^[&!]/.test(written) ? JSON.stringify(text) : written;
  if (text !== null && !name.includes("\n") && [...name].length <= MAX_KEY) return name;
  return `? ${name.replace(/\n[ \t]*(?=\S)/g, "\n  ")}\n`;
}

/** A scalar's own characters: `2024` is the text "2024", not a number. */
function scalarText(node: { value: unknown; source?: string }): string {
  return typeof node.value === "string" ? node.value : node.source ?? "";
}

function plainValue(value: unknown): unknown {
  if (value instanceof Map) return Object.fromEntries([...value].map(([key, item]) => [String(key), plainValue(item)]));
  return Array.isArray(value) ? value.map(plainValue) : value;
}

function entryText(entry: HeaderEntry | undefined): string | null {
  return entry && entry.value !== null ? entry.text?.trim() || null : null;
}

function entryType(entry: HeaderEntry | undefined): string | null {
  const text = typeof entry?.value === "string" ? entry.value.trim() : "";
  return text && !text.includes("\n") ? text : null;
}

function entryLabels(entry: HeaderEntry | undefined): string[] | null {
  if (!entry) return null;
  if (entry.items) return entry.items.flatMap((item) => item.text ?? []);
  const text = entryText(entry);
  return text === null ? [] : [text];
}

/** What a header states for the page's own fields, read as the server does; null where it says nothing. */
export function headerFields(header: string) {
  const { entries, problem } = readHeader(headerText(header));
  const find = (key: string) => entries.find((entry) => entry.key === key);
  const tags = entryLabels(find("tags"));
  const aliases = entryLabels(find("aliases"));
  return {
    problem,
    title: entryText(find("title")),
    type: entryType(find("type")),
    tags: tags && dedupe(tags.map((tag) => tag.trim()), (tag) => tag),
    aliases: aliases && dedupe(
      aliases.map((alias) => [...alias.trim().replace(/\s+/g, " ")].slice(0, 80).join("")),
      (alias) => alias.toLowerCase(),
    ).slice(0, 32),
    description: entryText(find(DESCRIPTION_KEY)),
  };
}

/** The header's keys that have no input of their own, in the author's order. */
export function headerProperties(header: string): HeaderEntry[] {
  return readHeader(headerText(header)).entries.filter((entry) => !FIELD_KEYS.includes(entry.key));
}

/** Whether a new property can take this name. */
export function propertyNameIsFree(header: string, name: string): boolean {
  return !FIELD_KEYS.includes(name) && !hasKey(header, name);
}

/** How many characters of a page its header takes, delimiters included. */
export function headerLength(markdown: string): number {
  return headerSpan(markdown)?.[2] ?? 0;
}

export function parsePageDocument(markdown: string, fallback: Partial<PageMetadata> = {}): ParsedPageDocument {
  const defaults: PageMetadata = {
    type: fallback.type?.trim() || DEFAULT_PAGE_TYPE,
    tags: fallback.tags ?? [],
    aliases: fallback.aliases ?? [],
  };
  const text = markdown.replace(/\r\n?/g, "\n");
  const span = headerSpan(text);
  if (!span) return { body: markdown, bodyStartLine: 1, header: "", metadata: defaults };
  // One blank line after the closing delimiter belongs to the header.
  const bodyStart = span[2] + (text[span[2]] === "\n" ? 1 : 0);
  const header = text.slice(0, bodyStart);
  const fields = headerFields(header);
  return {
    body: text.slice(bodyStart),
    bodyStartLine: header.split("\n").length,
    header,
    metadata: {
      type: fields.type ?? defaults.type,
      tags: fields.tags ?? defaults.tags,
      aliases: fields.aliases ?? defaults.aliases,
    },
  };
}

/** The header with the page's own values brought in, as it is saved. */
export function headerWithFields(header: string, metadata: PageMetadata, title: string): string {
  const fields = headerFields(header);
  // An unreadable header is saved as typed, never half-rewritten.
  if (fields.problem) return header;
  const changes: Record<string, HeaderValue> = {};
  const name = title.trim();
  // An input writes its key itself; here only a key the header lacks is added.
  if (!hasKey(header, "type")) changes.type = metadata.type;
  if (name && name !== fields.title) changes.title = name;
  if (metadata.tags.length > 0 && !hasKey(header, "tags")) changes.tags = metadata.tags;
  if (metadata.aliases.length > 0 && !hasKey(header, "aliases")) changes.aliases = metadata.aliases;
  return editHeader(header, changes) ?? header;
}

function hasKey(header: string, key: string) {
  return readHeader(headerText(header)).entries.some((entry) => entry.key === key);
}

function sameList(left: string[], right: string[]) {
  return left.length === right.length && left.every((item, index) => item === right[index]);
}

/**
 * Give keys new values (null removes a key). Every other key and all comments
 * stay. Returns null when that is impossible: the header is unreadable, or
 * another value repeats the edited one through an alias.
 */
export function editHeader(header: string, changes: Record<string, HeaderValue | null>, place: "top" | "end" = "top"): string | null {
  return writeHeader(header, Object.entries(changes).map(([key, value]) => ({
    key,
    write: (text, entry) => entryLines(text, entry, key, value),
    matches: (entry) => !entry || value === null
      ? !entry && value === null
      : typeof value === "string"
        ? entry.value === value
        : sameList(entry.items?.map((item) => item.text ?? "") ?? [], value),
  })), place);
}

/** Set one key to YAML the author typed, comments included; null when the result cannot be read. */
export function setHeaderYaml(header: string, key: string, yaml: string): string | null {
  const value = yaml.replace(/\r\n?/g, "\n").replace(/^\n+|\s+$/g, "");
  const lead = " ".repeat(valueIndent(value));
  const inline = ` ${value.replace(/\n(?=.)/g, `\n${lead}`)}\n`;
  const below = `\n${value.replace(/^(?=.)/gm, lead)}\n`;
  const nested = value.includes("\n") && !/^(?:[&!]\S* +)*[[{|>"'#]/.test(value);
  for (const written of nested ? [below, inline] : [inline, below]) {
    const result = writeHeader(header, [{
      key,
      typed: true,
      write: (text, entry) => {
        // The box does not show a comment inside `? key`.
        const above = entry ? entryComments(text, entry).filter((item) => item.start < entry.keyEnd) : [];
        return above.map(ownLine).join("") + keyLine(entry, key, written);
      },
      matches: (entry) => {
        // An anchor defined by another key can only be read in place.
        const alone = readHeader(`x:${written}`);
        // Blank lines after the value belong to a `|+` block too.
        const trimmed = (item: HeaderEntry) => said(item).replace(/(?:\\n)+"/g, '"');
        return entry !== undefined && (alone.problem !== null || trimmed(entry) === trimmed(alone.entries[0]));
      },
    }], "end");
    if (result !== null) return result;
  }
  return null;
}

/** Set one key to text the author typed: `3` is written as is, `a: b` as a string. */
export function setHeaderText(header: string, key: string, text: string): string | null {
  const find = (from: string) => readHeader(headerText(from)).entries.find((entry) => entry.key === key);
  if (typeof find(header)?.value !== "string" && !text.includes("\n")) {
    const plain = writeHeader(header, [{
      key,
      write: (source, entry) => scalarLines(source, entry, key, text),
      matches: (entry) => entry?.text === text,
    }], "end");
    if (plain !== null) return plain;
  }
  return editHeader(header, { [key]: text }, "end");
}

/** The YAML of one value and its comments, without the indentation it has inside the header. */
export function entryYaml(header: string, entry: HeaderEntry): string {
  // In `{a: 1, b: 2}` the line of a value holds other keys too.
  const text = plainText(headerText(header));
  const { keyEnd, valueEnd } = readHeader(text).entries.find((item) => item.key === entry.key) ?? entry;
  const [first, ...rest] = text.slice(keyEnd, typedEnd(text, valueEnd)).replace(/\n$/, "").split("\n");
  const indents = rest.filter((line) => line.trim()).map((line) => line.length - line.trimStart().length);
  const indent = Math.min(valueIndent(first.trim()), ...indents);
  const lines = rest.map((line) => line.slice(Math.min(indent, line.length - line.trimStart().length)));
  return (first.trim() ? [first.trim(), ...lines] : lines).join("\n");
}

/** How far a value stands inside its key. `|2` counts its own indentation. */
function valueIndent(value: string) {
  return /^(?:[&!]\S* +)*[|>][-+]?[1-9]/.test(value) ? 0 : 2;
}

/** What a value says, told apart where numbers or JSON would not: 1 and "1", .nan and null. */
function said(entry: HeaderEntry): string {
  return JSON.stringify([entry.value, entry.display]);
}

type HeaderComment = {
  start: number;
  /** With the blanks before the `#`. */
  text: string;
  /** Nothing else stands on its line. */
  alone: boolean;
};

function commentsIn(text: string): HeaderComment[] {
  const comments: HeaderComment[] = [];
  let at = 0;
  let blanks = "";
  let lineStart = 0;
  for (const token of new Lexer().lex(text)) {
    // The lexer marks documents and scalars with characters that are not in the text.
    if (token === "\u0002" || token === "\u0018" || token === "\u001f") continue;
    if (token.startsWith("#") && (at === 0 || /\s/.test(text[at - 1]))) {
      const start = at - blanks.length;
      comments.push({ start, text: blanks + token.trimEnd(), alone: start === lineStart });
    }
    at += token.length;
    blanks = /^[ \t]+$/.test(token) ? token : "";
    const newline = token.lastIndexOf("\n");
    if (newline >= 0) lineStart = at - token.length + newline + 1;
  }
  return comments;
}

/** The end of what the author can type for a value: indented comments below it are part of it. */
function typedEnd(text: string, valueEnd: number) {
  const end = lineEnd(text, valueEnd);
  return end + (/^(?:(?:[ \t]*\n)*[ \t]+#.*(?:\n|$))*/.exec(text.slice(end))?.[0].length ?? 0);
}

function ownLine(comment: HeaderComment) {
  return `${comment.text.trim()}\n`;
}

function tailOf(comment: HeaderComment) {
  return comment.text.startsWith("#") ? ` ${comment.text}` : comment.text;
}

/** The comment that stays beside the key, and those on lines of their own. */
function beside(comments: HeaderComment[]): [tail: string, above: HeaderComment[]] {
  const first = comments.find((item) => !item.alone);
  return [first ? tailOf(first) : "", comments.filter((item) => item !== first)];
}

function lineEnd(text: string, index: number) {
  const newline = text.indexOf("\n", index);
  return newline < 0 ? text.length : newline + 1;
}

function lineStartOf(text: string, index: number) {
  return text.lastIndexOf("\n", index - 1) + 1;
}

function entryComments(text: string, entry: HeaderEntry, withKey = false) {
  const end = lineEnd(text, entry.valueEnd);
  return commentsIn(text).filter((item) =>
    item.start >= entry.start && item.start < end
    // A list as a key can hold comments, which stay in it.
    && (withKey || !entry.name.includes(item.text.trim())));
}

/**
 * The same header with every key as `key: value` at the start of a line. One
 * `{key: value}` mapping, a mapping indented as a whole and `? key` are
 * rewritten; any other header is returned as it is.
 */
function plainText(text: string): string {
  const { entries, flow } = readHeader(text);
  if (flow) return withoutBraces(text, entries);
  if (entries.length === 0) return text;
  const indent = /^ */.exec(text.slice(lineStartOf(text, entries[0].start)))?.[0].length ?? 0;
  if (indent > 0) return plainText(text.replace(new RegExp(`^ {1,${indent}}`, "gm"), ""));
  const comments = commentsIn(text);
  let plain = "";
  let at = 0;
  for (const entry of entries) {
    const start = lineStartOf(text, entry.start);
    if (text.slice(start, entry.start).trim() !== "?" || entry.name.endsWith("\n")) continue;
    plain += text.slice(at, start);
    plain += comments.filter((item) => item.start >= start && item.start < entry.keyEnd).map(ownLine).join("");
    plain += `${entry.name}:`;
    at = entry.keyEnd;
    if (entry.block && !text.slice(at, entry.valueStart).includes("\n")) {
      // `: - a` holds its list on the line of the colon.
      plain += `\n${" ".repeat(entry.valueStart - lineStartOf(text, entry.valueStart))}`;
      at = entry.valueStart;
    }
  }
  return plain + text.slice(at);
}

function withoutBraces(text: string, entries: HeaderEntry[]): string {
  const comments = commentsIn(text);
  let plain = "";
  const linesUntil = (end: number) => {
    while (comments.length > 0 && comments[0].start < end) plain += ownLine(comments.shift()!);
  };
  entries.forEach((entry, index) => {
    linesUntil(entry.valueStart);
    const value = text.slice(entry.valueStart, entry.valueEnd).replace(/\n[ \t]*(?=\S)/g, "\n  ");
    plain += `${entry.name}:${value && ` ${value}`}`;
    while (comments.length > 0 && comments[0].start < entry.valueEnd) comments.shift();
    const end = Math.min(lineEnd(text, entry.valueEnd), entries[index + 1]?.start ?? text.length);
    if (comments.length > 0 && comments[0].start < end) plain += tailOf(comments.shift()!);
    plain += "\n";
  });
  linesUntil(text.length);
  return plain;
}

type HeaderChange = {
  key: string;
  /** The new lines of the key. */
  write: (text: string, entry: HeaderEntry | undefined) => string;
  matches: (entry: HeaderEntry | undefined) => boolean;
  /** The author typed everything after the colon, comments included. */
  typed?: boolean;
};

function writeHeader(header: string, changes: HeaderChange[], place: "top" | "end"): string | null {
  if (changes.length === 0) return header;
  const source = headerText(header);
  const before = readHeader(source);
  if (before.problem) return null;
  let text = plainText(source);
  const comments = commentsIn(source).map((item) => item.text.trim());
  const { entries } = readHeader(text);
  let added = "";
  const written: Array<[start: number, end: number, lines: string]> = [];
  for (const change of changes) {
    const entry = entries.find((item) => item.key === change.key);
    const lines = change.write(text, entry);
    if (!entry) {
      added += lines;
      continue;
    }
    let end = lineEnd(text, entry.valueEnd);
    if (change.typed) {
      end = typedEnd(text, entry.valueEnd);
      const replaced = commentsIn(text).filter((item) => item.start >= entry.keyEnd && item.start < end);
      for (const item of replaced) comments.splice(comments.indexOf(item.text.trim()), 1);
    }
    // Blank lines after a removed key could join the text of the key above.
    if (change.matches(undefined)) end += /^(?:[ \t]*\n)*/.exec(text.slice(end))?.[0].length ?? 0;
    written.push([lineStartOf(text, entry.start), end, lines]);
  }
  for (const [start, end, lines] of written.sort((left, right) => right[0] - left[0])) {
    text = text.slice(0, start) + lines + text.slice(end);
  }
  const edited = place === "top" ? added + text : text + added;
  const after = readHeader(edited);
  const named = new Set(changes.map((change) => change.key));
  const kept = (entries: HeaderEntry[]) => JSON.stringify(entries.filter((entry) => !named.has(entry.key)).map((entry) => [entry.key, said(entry)]));
  if (after.problem || kept(after.entries) !== kept(before.entries)) return null;
  if (!changes.every((change) => change.matches(after.entries.find((entry) => entry.key === change.key)))) return null;
  const left = commentsIn(edited).map((item) => item.text.trim());
  for (const comment of comments) {
    const index = left.indexOf(comment);
    if (index < 0) return null;
    left.splice(index, 1);
  }
  if (!edited.trim()) return "";
  const span = headerSpan(header);
  const result = span ? header.slice(0, span[0]) + edited + header.slice(span[1]) : `---\n${edited}---\n`;
  const taken = headerSpan(result);
  return taken && result.slice(taken[0], taken[1]) === edited ? result : null;
}

function keyLine(entry: HeaderEntry | undefined, key: string, rest: string) {
  return `${entry?.name ?? renderKey(key)}:${rest}`;
}

/** One key with this scalar and the comments that stood in the old value. */
function scalarLines(text: string, entry: HeaderEntry | undefined, key: string, scalar: string): string {
  const [tail, above] = beside(entry ? entryComments(text, entry) : []);
  return above.map(ownLine).join("") + keyLine(entry, key, ` ${scalar.replace(/^.*/, (line) => line + tail)}\n`);
}

/** One key with its new value and the comments that stood in the old one. */
function entryLines(text: string, entry: HeaderEntry | undefined, key: string, value: HeaderValue | null): string {
  const comments = entry ? entryComments(text, entry, value === null) : [];
  if (value === null) return comments.map(ownLine).join("");
  if (typeof value === "string") {
    // A value the author quoted stays quoted.
    const quoted = entry && /["']/.test(text[entry.valueStart] ?? "") && !value.includes("\n");
    return scalarLines(text, entry, key, quoted ? JSON.stringify(value) : renderScalar(value));
  }
  // The entries of an alias stand in another key.
  const items = (entry?.items ?? []).filter((item) => entry && item.start >= entry.valueStart && item.start < entry.valueEnd);
  const listEnd = !entry ? 0 : entry.block ? lineEnd(text, entry.valueEnd) : entry.valueEnd;
  const first = items[0]?.start ?? listEnd;
  const inList = (item: HeaderComment) => item.start >= first && item.start < listEnd;
  const [tail, above] = beside(comments.filter((item) => !inList(item)));
  const own = comments.filter(inList);
  if (value.length === 0) return `${[...above, ...own].map(ownLine).join("")}${keyLine(entry, key, ` []${tail}\n`)}`;
  const indent = entry?.block && items.length > 0 ? /^ */.exec(text.slice(lineStartOf(text, first)))?.[0] ?? "" : "  ";
  const wanted = new Set(value);
  const kept = new Map<string, string>();
  let waiting = "";
  items.forEach((item, index) => {
    const following = items[index + 1]?.start ?? listEnd;
    const itemLine = lineEnd(text, item.end);
    let tails = "";
    let onLines = "";
    let below = "";
    while (own.length > 0 && own[0].start < following) {
      const note = own.shift()!;
      if (note.start < item.end || note.start >= itemLine) below += indent + ownLine(note);
      else {
        tails += tailOf(note);
        onLines += indent + ownLine(note);
      }
    }
    if (item.text !== null && wanted.has(item.text) && !kept.has(item.text)) {
      kept.set(item.text, `${waiting}${indent}- ${item.own ? text.slice(item.start, item.end) : renderScalar(item.text)}${tails}\n${below}`);
      waiting = "";
    } else waiting += onLines + below;
  });
  const lines = value.map((item) => kept.get(item) ?? `${indent}- ${renderScalar(item)}\n`).join("");
  return `${keyLine(entry, key, `${tail}\n`)}${above.map((item) => indent + ownLine(item)).join("")}${lines}${waiting}`;
}

function renderScalar(value: string): string {
  // Several lines of text stay lines instead of one escaped string.
  if (/^\S.*\n(?:.*\n)*.*\S$/.test(value) && !/[^\P{C}\n]/u.test(value)) return `|-\n${value.replace(/^(?=.)/gm, "  ")}`;
  return PLAIN.test(value) && !RESERVED.has(value.toLowerCase()) ? value : JSON.stringify(value);
}

function renderKey(key: string): string {
  return /^[\p{L}\p{N}_][\p{L}\p{N}_ .-]*$/u.test(key) && !RESERVED.has(key.toLowerCase()) ? key : JSON.stringify(key);
}

function dedupe(values: string[], keyOf: (value: string) => string) {
  const seen = new Set<string>();
  return values.filter((value) => {
    const key = keyOf(value);
    if (!value || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}
